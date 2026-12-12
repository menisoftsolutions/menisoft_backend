import uuid

from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.db.models.signals import post_delete
from django.dispatch import receiver

from accounts.models import User
from staff.storage import PrivateStorage


def photo_path(staff, filename):
    return f'staff/photos/{uuid.uuid4().hex}.webp'


def document_path(document, filename):
    return f'staff/documents/{uuid.uuid4().hex}'


class StaffMember(models.Model):
    """An employee's record, and perhaps a login."""

    # their sign-in, if they have ever had one; on while it has a role
    user = models.OneToOneField(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='staff_member')
    full_name = models.CharField(max_length=150)
    employee_id = models.CharField(max_length=30)
    photo = models.FileField(upload_to=photo_path, storage=PrivateStorage(), blank=True)
    # the face in the photo as numbers, for face check-in; set with the photo
    face = models.JSONField(null=True, blank=True, editable=False)
    job_title = models.ForeignKey('staff_setup.JobTitle', on_delete=models.PROTECT, related_name='staff')
    branch = models.ForeignKey('branches.Branch', on_delete=models.PROTECT, related_name='staff')

    # other places they may check in at
    extra_branches = models.ManyToManyField('branches.Branch', blank=True, related_name='visiting_staff')


    work_type = models.ForeignKey('staff_setup.WorkType', on_delete=models.PROTECT, related_name='staff')
    # [{"day": 0, "start": "09:00", "end": "17:00"}], Monday is 0
    hours = models.JSONField(default=list, blank=True)

    # ten digits, as normalize_phone() spells it
    phone = models.CharField(max_length=20, unique=True)
    email = models.EmailField(blank=True)
    joining_date = models.DateField()

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['full_name', 'id']
        constraints = [
            models.UniqueConstraint(Lower('employee_id'), name='staff_employee_id_unique_ignoring_case'),
            models.UniqueConstraint(
                Lower('email'), condition=~Q(email=''), name='staff_email_unique_ignoring_case'),
        ]

    def __str__(self):
        return f'{self.full_name} ({self.employee_id})'

    @property
    def photo_name(self):
        return self.photo.name.rsplit('/', 1)[-1] if self.photo else None

    @property
    def role(self):
        return self.user.role if self.user else None

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.user:
            # they sign in with what the record says
            self.user.name = self.full_name
            self.user.phone_number = self.phone
            self.user.email = self.email
            self.user.is_active = self.is_active and self.user.role_id is not None
            self.user.save()


class StaffDocument(models.Model):
    class Kind(models.TextChoices):
        AADHAAR = 'aadhaar', 'Aadhaar'
        PAN = 'pan', 'PAN'
        CERTIFICATE = 'certificate', 'Certificate'
        RESUME = 'resume', 'Resume'
        OFFER_LETTER = 'offer_letter', 'Offer letter'
        OTHER = 'other', 'Other'

    staff = models.ForeignKey(StaffMember, on_delete=models.CASCADE, related_name='documents')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    # the file's name on the computer it came from
    name = models.CharField(max_length=150)
    file = models.FileField(upload_to=document_path, storage=PrivateStorage())
    content_type = models.CharField(max_length=50)
    size = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.get_kind_display()} of {self.staff}'


def delete_file(field_file):
    """Remove a stored file once the change to the database is final."""
    if field_file:
        storage, name = field_file.storage, field_file.name
        transaction.on_commit(lambda: storage.delete(name))


@receiver(post_delete, sender=StaffMember)
def delete_photo(sender, instance, **kwargs):
    delete_file(instance.photo)


@receiver(post_delete, sender=StaffMember)
def delete_login(sender, instance, **kwargs):
    User.objects.filter(pk=instance.user_id, is_superuser=False).delete()


@receiver(post_delete, sender=StaffDocument)
def delete_document(sender, instance, **kwargs):
    delete_file(instance.file)
