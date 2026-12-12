from django.db.models import F

from projects.models import Project


def take_number(project):
    """The project's next task number. Call it inside a transaction: the update locks the project's row,
    so two tasks at once get two numbers."""
    Project.objects.filter(pk=project.pk).update(last_task_number=F("last_task_number") + 1)
    project.refresh_from_db(fields=["last_task_number"])
    return project.last_task_number
