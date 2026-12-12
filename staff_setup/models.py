"""The lists the staff form chooses from, managed under Settings."""

from django.db import models
from django.db.models.functions import Lower


class StaffOption(models.Model):
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=255, blank=True)
    # inactive options stay on old records but are no longer offered
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ['name', 'id']

    def __str__(self):
        
        return self.name


class JobTitle(StaffOption):
    class Meta(StaffOption.Meta):
        constraints = [
            models.UniqueConstraint(Lower('name'), name='job_title_name_unique_ignoring_case'),
        ]


class WorkType(StaffOption):
    # the staff form insists on working days
    asks_days = models.BooleanField(default=False)

    class Meta(StaffOption.Meta):
        constraints = [
            models.UniqueConstraint(Lower('name'), name='work_type_name_unique_ignoring_case'),
        ]
