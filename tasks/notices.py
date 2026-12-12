"""What the bell says about tasks, and to whom."""

from accounts.models import User
from notifications.send import notify
from tasks.access import in_charge


def _tell(users, task, *, actor=None, kind, title, body):
    """`actor` is the one who did it, who need not hear; none when it was the client."""
    people = {user.pk: user for user in users if user and user.is_active and user != actor}
    page = "/tickets" if task.is_ticket else "/tasks"
    notify(people.values(), kind=kind, title=title, body=body[:300], url=f"{page}?task={task.pk}")


def _assignee(task):
    return task.assignee.user if task.assignee else None


def tell_assignee(task, actor):
    _tell([_assignee(task)], task, actor=actor, kind="task_assigned", title=f"{task.key} is yours",
          body=f"{actor.name} gave you “{task.title}”.")


def tell_review(task, actor):
    """It is ready to check, for those who may finish it."""
    _tell(in_charge(task), task, actor=actor, kind="task_review", title=f"{task.key} is ready to review",
          body=f"{actor.name} moved “{task.title}” to Review.")


def _tell_word(task, user, contact, words):
    """Something was written or sent on it: for those on the task, and those in charge when it is from the client."""
    people = [_assignee(task), task.created_by, *(in_charge(task) if contact else [])]
    _tell(people, task, actor=user, kind="task_comment",
          title=f"New message on {task.key}" if user else f"The client wrote on {task.key}",
          body=f"{(user or contact).name}: {words}")


def tell_comment(comment):
    _tell_word(comment.task, comment.author, comment.contact, comment.text)


def tell_file(task_file):
    _tell_word(task_file.task, task_file.uploaded_by, task_file.contact, f"sent {task_file.name}")


def tell_team(task, actor):
    """It was sent on to another team."""
    _tell(in_charge(task), task, actor=actor, kind="task_client", title=f"{task.key} is for {task.for_team.name}",
          body=f"{actor.name} sent “{task.title}” to your team. Assign it to someone.")


def tell_raised(task):
    """A ticket from the client: for those in charge to give to someone, or the owners when nobody is."""
    people = in_charge(task) or User.objects.filter(is_superuser=True)
    title = f"New ticket {task.key}" + (f" for {task.for_team.name}" if task.for_team else "")
    _tell(people, task, kind="task_client", title=title,
          body=f"{task.raised_by.name}: “{task.title}”. Assign it to someone.")
