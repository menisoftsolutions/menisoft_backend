"""The work on a project, numbered after its key (SUD-12): tasks the team plans, and tickets the client raises."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from staff.models import delete_file
from staff.storage import PrivateStorage


def file_path(task_file, filename):
    return f'tasks/{uuid.uuid4().hex}'


class Task(models.Model):
    class Kind(models.TextChoices):
        TASK = 'task', 'Task'
        BUG = 'bug', 'Bug'

    class Status(models.TextChoices):
        TODO = 'todo', 'To do'
        IN_PROGRESS = 'in_progress', 'In progress'
        REVIEW = 'review', 'Review'
        DONE = 'done', 'Done'

    class Priority(models.IntegerChoices):
        LOW = 1, 'Low'
        MEDIUM = 2, 'Medium'
        HIGH = 3, 'High'
        URGENT = 4, 'Urgent'

    project = models.ForeignKey('projects.Project', on_delete=models.CASCADE, related_name='tasks')
    # 12 in SUD-12; never used again, even when the task is deleted
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    description = models.TextField(max_length=5000, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.TASK)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    priority = models.PositiveSmallIntegerField(choices=Priority.choices, default=Priority.MEDIUM)
    assignee = models.ForeignKey(
        'staff.StaffMember', on_delete=models.SET_NULL, null=True, blank=True, related_name='tasks')
    due_date = models.DateField(null=True, blank=True)
    # raised by the client and listed apart from the tasks; a lead gives it to someone
    is_ticket = models.BooleanField(default=False)
    # the team a ticket is for, whose lead gives it to one of them; none for any team
    team = models.ForeignKey(
        'teams.Team', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # kept from the client's portal
    is_internal = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # or someone at the client, from the portal
    raised_by = models.ForeignKey(
        'clients.ClientContact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # the most pressing first, then the soonest due
        ordering = ['-priority', models.F('due_date').asc(nulls_last=True), 'id']
        constraints = [
            models.UniqueConstraint(fields=['project', 'number'], name='task_number_once_in_project'),
        ]

    def __str__(self):
        return f'{self.key}: {self.title}'

    @property
    def for_team(self):
        """The team whose lead looks after this ticket, while it has one."""
        team = self.team if self.is_ticket else None
        return team if team and team.is_active and team.lead_id else None

    @property
    def key(self):
        return f'{self.project.key}-{self.number}'


class TaskComment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # or someone at the client, from the portal
    contact = models.ForeignKey(
        'clients.ClientContact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    text = models.TextField(max_length=5000)
    # only staff see it, unless it was written for the client too
    is_internal = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.author or self.contact} on {self.task}'


class TaskFile(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='files')
    # the file's name on the computer it came from
    name = models.CharField(max_length=150)
    file = models.FileField(upload_to=file_path, storage=PrivateStorage())
    content_type = models.CharField(max_length=50)
    size = models.PositiveIntegerField()
    # only staff see it, unless it is shown to the client or came from them
    is_internal = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # or someone at the client, from the portal
    contact = models.ForeignKey(
        'clients.ClientContact', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return self.name


@receiver(post_delete, sender=TaskFile)
def delete_stored_file(sender, instance, **kwargs):
    delete_file(instance.file)
