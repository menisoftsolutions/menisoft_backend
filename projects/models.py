"""Work Menisoft does for a client. Issues and boards hang off a project."""

from django.db import models
from django.db.models.functions import Lower


class Project(models.Model):
    class Kind(models.TextChoices):
        WEBSITE = 'website', 'Website'
        WEB_APP = 'web_app', 'Web app'
        MOBILE_APP = 'mobile_app', 'Mobile app'
        CRM_ERP = 'crm_erp', 'CRM / ERP'
        MARKETING = 'marketing', 'Digital marketing'
        DESIGN = 'design', 'Design'
        MEDIA = 'media', 'Media support'
        OTHER = 'other', 'Other'

    class Status(models.TextChoices):
        PLANNING = 'planning', 'Planning'
        IN_PROGRESS = 'in_progress', 'In progress'
        UAT = 'uat', 'Client testing (UAT)'
        LIVE = 'live', 'Live'
        SUPPORT = 'support', 'Support / AMC'
        ON_HOLD = 'on_hold', 'On hold'
        CLOSED = 'closed', 'Closed'

    client = models.ForeignKey('clients.Client', on_delete=models.PROTECT, related_name='projects')
    name = models.CharField(max_length=150)
    # short and unique, the prefix of its issue numbers: KAV in KAV-12
    key = models.CharField(max_length=10)
    # what we build for them, one or more Kind values: ["website", "mobile_app"]
    kinds = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PLANNING)
    description = models.TextField(max_length=2000, blank=True)
    start_date = models.DateField(null=True, blank=True)
    deadline = models.DateField(null=True, blank=True)
    # the project manager at Menisoft
    lead = models.ForeignKey(
        'staff.StaffMember', on_delete=models.SET_NULL, null=True, blank=True, related_name='led_projects')
    # the number its newest task took: 12 for SUD-12
    last_task_number = models.PositiveIntegerField(default=0, editable=False)
    # off: archived, out of every list and the portal
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['client__name', 'name', 'id']
        constraints = [
            models.UniqueConstraint(Lower('key'), name='project_key_unique_ignoring_case'),
        ]

    def __str__(self):
        return f'{self.key}: {self.name}'

    @property
    def kind_labels(self):
        labels = dict(self.Kind.choices)
        return [labels.get(kind, kind) for kind in self.kinds]

    def save(self, *args, **kwargs):
        self.key = self.key.strip().upper()
        super().save(*args, **kwargs)


class ProjectMember(models.Model):
    """Someone at Menisoft working on a project. One person may be on many projects."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='members')
    staff = models.ForeignKey('staff.StaffMember', on_delete=models.CASCADE, related_name='project_memberships')
    # the team they were added with, if any
    team = models.ForeignKey('teams.Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # here because a team kept in sync has them; they go when they leave every such team
    via_sync = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['staff__full_name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['project', 'staff'], name='project_member_once'),
        ]

    def __str__(self):
        return f'{self.staff} on {self.project.key}'


class ProjectTeam(models.Model):
    """A team kept in sync with a project: who joins or leaves the team joins or leaves the project."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='synced_teams')
    team = models.ForeignKey('teams.Team', on_delete=models.CASCADE, related_name='synced_projects')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['team__name']
        constraints = [
            models.UniqueConstraint(fields=['project', 'team'], name='project_team_once'),
        ]

    def __str__(self):
        return f'{self.team} kept in sync with {self.project.key}'
