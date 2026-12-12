import uuid

from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from staff.models import delete_file
from staff.storage import PrivateStorage


def photo_path(record, filename):
    return f'attendance/{uuid.uuid4().hex}.webp'


class Attendance(models.Model):
    """One staff member's day. See rules.with_day_status for what a day with no record counts as."""

    class Status(models.TextChoices):
        PRESENT = 'present', 'Present'
        # they came, but after their hours had begun and the branch's grace time had passed
        LATE = 'late', 'Late'
        ABSENT = 'absent', 'Absent'
        # time off, named as the leave requests that give it
        CASUAL = 'casual', 'Casual leave'
        SICK = 'sick', 'Sick leave'
        COMP_OFF = 'comp_off', 'Comp-off'
        PERMISSION = 'permission', 'Permission'
        HALF_DAY = 'half_day', 'Half day'

    class Mode(models.TextChoices):
        FACE = 'face', 'Face check'
        MANUAL = 'manual', 'Entered by the office'

    staff = models.ForeignKey('staff.StaffMember', on_delete=models.CASCADE, related_name='attendance')
    date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PRESENT)
    mode = models.CharField(max_length=10, choices=Mode.choices)
    # the one they checked in at; an online one when they came from elsewhere;
    # none on a work-from-home day, away from their branches
    branch = models.ForeignKey('branches.Branch', on_delete=models.SET_NULL, null=True, blank=True)

    # what the camera saw, where, and when
    check_in = models.DateTimeField(null=True, blank=True)
    in_photo = models.FileField(upload_to=photo_path, storage=PrivateStorage(), blank=True)
    in_address = models.CharField(max_length=500, blank=True)
    in_latitude = models.FloatField(null=True, blank=True)
    in_longitude = models.FloatField(null=True, blank=True)
    check_out = models.DateTimeField(null=True, blank=True)
    out_photo = models.FileField(upload_to=photo_path, storage=PrivateStorage(), blank=True)
    out_address = models.CharField(max_length=500, blank=True)
    out_latitude = models.FloatField(null=True, blank=True)
    out_longitude = models.FloatField(null=True, blank=True)

    # who last set the status or the times
    edited_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ['-date', '-id']
        constraints = [
            models.UniqueConstraint(fields=['staff', 'date'], name='attendance_one_a_day'),
        ]

    def __str__(self):
        return f'{self.staff} on {self.date}'


class AttendanceOtp(models.Model):
    """A code from the office that lets someone check in or out once, from outside their branches."""

    staff = models.ForeignKey('staff.StaffMember', on_delete=models.CASCADE, related_name='attendance_otps')
    code = models.CharField(max_length=6)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    # who generated it
    created_by = models.ForeignKey('accounts.User', on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


@receiver(post_delete, sender=Attendance)
def delete_photos(sender, instance, **kwargs):
    delete_file(instance.in_photo)
    delete_file(instance.out_photo)
