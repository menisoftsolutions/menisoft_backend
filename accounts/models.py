import re

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.functional import cached_property


def normalize_phone(value):
    """One spelling per number, so it can be unique and be typed any way at
    sign-in. Separators go, and an Indian number keeps only its ten digits:
    "+91 98765 43210", "098765-43210" and "9876543210" are all "9876543210".
    Other countries keep their "+" and code."""
    value = (value or '').strip()
    digits = re.sub(r'\D', '', value)
    if len(digits) == 12 and digits.startswith('91'):
        return digits[2:]
    if len(digits) == 11 and digits.startswith('0'):
        return digits[1:]
    if value.startswith('+') and digits:
        return f'+{digits}'
    return digits


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, name, password=None, **extra_fields):
        if not email and not extra_fields.get('phone_number'):
            raise ValueError('Users must have an email address or a phone number.')

        user = self.model(email=email, name=name, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, name, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')

        return self.create_user(email, name, password, **extra_fields)


class Permission(models.Model):
    """One thing a role can allow. Added by seed_permissions or in Django admin."""

    # what the code checks, e.g. "branches.view"
    code = models.CharField(max_length=60, unique=True)
    name = models.CharField(max_length=80)
    # the heading it sits under in the role form
    module = models.CharField(max_length=80)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.module}: {self.name}'


class Role(models.Model):
    """What the people who have it may do in the admin panel."""

    name = models.CharField(max_length=80)
    description = models.CharField(max_length=255, blank=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name='roles')
    # an inactive role stays with those who have it but is no longer offered
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(Lower('name'), name='role_name_unique_ignoring_case'),
        ]

    def __str__(self):
        return self.name

    @property
    def codes(self):
        return {permission.code for permission in self.permissions.all()}


class User(AbstractBaseUser):
    """An admin panel login: email or phone number, and a password. There is
    no username."""

    name = models.CharField(max_length=150)
    # null when they sign in by phone only
    email = models.EmailField(unique=True, null=True, blank=True)
    # Also a sign-in name, so no two accounts share one. Stored as
    # normalize_phone() spells it.
    phone_number = models.CharField(max_length=20, blank=True)

    # without one, only a superuser can do anything
    role = models.ForeignKey(Role, on_delete=models.PROTECT, null=True, blank=True, related_name='users')

    # Off means the panel refuses this login, including any token it holds.
    is_active = models.BooleanField(default=True)
    # Django admin (/admin/) access, not admin panel access.
    is_staff = models.BooleanField(default=False)
    is_superuser = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    EMAIL_FIELD = 'email'
    REQUIRED_FIELDS = ['name', 'phone_number']

    class Meta:
        ordering = ['name']
        constraints = [
            # many accounts may have no phone number
            models.UniqueConstraint(
                fields=['phone_number'],
                condition=~Q(phone_number=''),
                name='user_phone_number_unique',
                violation_error_message='A user with this phone number already exists.',
            ),
        ]

    def __str__(self):
        return f'{self.name} <{self.email or self.phone_number}>'

    @cached_property
    def permissions(self):
        """The codes of what they may do in the admin panel."""
        if self.is_superuser:
            return set(Permission.objects.values_list('code', flat=True))
        return self.role.codes if self.role else set()

    def can(self, code):
        return self.is_superuser or code in self.permissions

    def can_all(self, codes):
        return self.is_superuser or self.permissions.issuperset(codes)

    def clean(self):
        super().clean()
        # Before the unique check, so the Django admin form compares the
        # spelling that will be saved and reports a taken number on the form.
        self.phone_number = normalize_phone(self.phone_number)

    def save(self, *args, **kwargs):
        # Lower-cased here, not only in the manager, so the Django admin form
        # cannot create a second account that differs only by case.
        self.email = (self.email or '').strip().lower() or None
        self.phone_number = normalize_phone(self.phone_number)
        super().save(*args, **kwargs)

    # Called by django.contrib.admin only; superusers get everything.
    def has_perm(self, perm, obj=None):
        return self.is_active and self.is_superuser

    def has_module_perms(self, app_label):
        return self.is_active and self.is_superuser
