"""The companies Menisoft works for, and the people at each who sign in to the client portal."""

from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from accounts.models import normalize_phone


class Client(models.Model):
    name = models.CharField(max_length=150)
    # CL-001 style, unique ignoring case
    code = models.CharField(max_length=30)
    industry = models.CharField(max_length=100, blank=True)
    gst_number = models.CharField(max_length=20, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(max_length=500, blank=True)
    city = models.CharField(max_length=100, blank=True)
    # who at Menisoft looks after them
    account_manager = models.ForeignKey(
        'staff.StaffMember', on_delete=models.SET_NULL, null=True, blank=True, related_name='managed_clients')
    # seen only inside Menisoft
    notes = models.TextField(max_length=2000, blank=True)
    # off: none of their people can sign in
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(Lower('code'), name='client_code_unique_ignoring_case'),
        ]

    def __str__(self):
        return f'{self.name} ({self.code})'


class ClientContact(models.Model):
    """Someone at a client, and perhaps their portal login."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='contacts')
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=100, blank=True)
    # either signs them in; each is unique across every client when set
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    # an owner sees every project of the client, new ones included
    is_owner = models.BooleanField(default=False)
    # the projects someone who is not an owner may see
    projects = models.ManyToManyField('projects.Project', blank=True, related_name='contacts')
    can_login = models.BooleanField(default=False)
    password = models.CharField(max_length=128, blank=True)
    last_login = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_owner', 'name', 'id']
        constraints = [
            models.UniqueConstraint(
                Lower('email'), condition=~Q(email=''), name='client_contact_email_unique_ignoring_case'),
            models.UniqueConstraint(
                fields=['phone'], condition=~Q(phone=''), name='client_contact_phone_unique'),
        ]

    def __str__(self):
        return f'{self.name} at {self.client.name}'

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        self.phone = normalize_phone(self.phone)
        super().save(*args, **kwargs)

    def set_password(self, raw):
        self.password = make_password(raw)

    def check_password(self, raw):
        return bool(self.password) and check_password(raw, self.password)

    @property
    def may_sign_in(self):
        return self.can_login and bool(self.password) and self.client.is_active

    def visible_projects(self):
        """What the portal shows them: every project for an owner, else the ones given."""
        projects = self.client.projects.filter(is_active=True)
        return projects if self.is_owner else projects.filter(pk__in=self.projects.values('pk'))
