from django.db import models
from django.db.models.functions import Lower


class Branch(models.Model):
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=30)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True, max_length=500)
    # where staff check in; an online branch has no place to be
    is_online = models.BooleanField(default=False)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    radius_m = models.PositiveIntegerField('radius in metres', default=150)
    grace_minutes = models.PositiveSmallIntegerField(
        'grace time in minutes', default=0,
        help_text='A check-in up to this many minutes after the start of their hours is still on time.')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'id']
        verbose_name_plural = 'branches'
        constraints = [
            models.UniqueConstraint(Lower('code'), name='branch_code_unique_ignoring_case'),
        ]

    def __str__(self):
        return f'{self.name} ({self.code})'
