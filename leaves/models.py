import uuid

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from staff.models import delete_file
from staff.storage import PrivateStorage


def document_path(leave, filename):
    return f'leaves/{uuid.uuid4().hex}'


class LeaveRequest(models.Model):
    """Time off, or a day working from home, that someone asks for and an approver decides on."""

    class Kind(models.TextChoices):
        CASUAL = 'casual', 'Casual leave'
        SICK = 'sick', 'Sick leave'
        WORK_FROM_HOME = 'work_from_home', 'Work from home'
        PERMISSION = 'permission', 'Permission'
        HALF_DAY = 'half_day', 'Half day'
        COMP_OFF = 'comp_off', 'Comp-off'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    # who asked
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='leave_requests')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    # a one-day request starts and ends on its date
    start_date = models.DateField()
    end_date = models.DateField()
    # permission and half day only
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    reason = models.TextField()
    document = models.FileField(upload_to=document_path, storage=PrivateStorage(), blank=True)
    # the document's name on the computer it came from, and what kind of file it is
    document_name = models.CharField(max_length=150, blank=True)
    document_type = models.CharField(max_length=50, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.get_kind_display()}: {self.user}'


# what each kind asks for besides the reason; comp-off is just a date
RANGE_KINDS = {LeaveRequest.Kind.CASUAL, LeaveRequest.Kind.SICK, LeaveRequest.Kind.WORK_FROM_HOME}
TIMED_KINDS = {LeaveRequest.Kind.PERMISSION, LeaveRequest.Kind.HALF_DAY}


# the kinds with a paid number: casual and sick leave in days, permission and half day in times
LIMITED_KINDS = [
    LeaveRequest.Kind.CASUAL, LeaveRequest.Kind.SICK,
    LeaveRequest.Kind.PERMISSION, LeaveRequest.Kind.HALF_DAY,
]


class LeaveAllowance(models.Model):
    """How many of one kind are paid in a month or a year, set on the Leave policy page. Past the
    number a request still goes through, marked unpaid. A kind with no row has no limit."""

    class Period(models.TextChoices):
        MONTH = 'month', 'Per month'
        YEAR = 'year', 'Per year'

    kind = models.CharField(max_length=20, choices=LeaveRequest.Kind.choices, unique=True)
    count = models.PositiveSmallIntegerField()
    period = models.CharField(max_length=5, choices=Period.choices)

    def __str__(self):
        return f'{self.get_kind_display()}: {self.count} {self.get_period_display().lower()}'


@receiver(post_delete, sender=LeaveRequest)
def delete_document(sender, instance, **kwargs):
    delete_file(instance.document)
