"""What a board is asked for, by staff and by clients. Finished work piles up, so it comes by date and a few at a
time; what is still open always comes whole."""

import datetime
from typing import Annotated, Optional

from ninja import Schema
from pydantic import Field

from tasks.models import Task


class BoardParams(Schema):
    # true: the client's tickets. false: the work in hand, which is the tasks and the tickets given to someone
    tickets: Optional[bool] = None
    # finished on or between these days
    done_from: Optional[datetime.date] = None
    done_to: Optional[datetime.date] = None
    done_limit: Annotated[int, Field(ge=1, le=500)] = 20


def of_kind(tasks, tickets):
    if tickets is None:
        return tasks
    return tasks.filter(is_ticket=True) if tickets else tasks.exclude(is_ticket=True, assignee=None)


def with_done(tasks, params):
    """Every open one, the latest finished of those days, how many there were then, and in all."""
    finished = tasks.filter(status=Task.Status.DONE)
    found = finished
    if params.done_from:
        found = found.filter(done_at__date__gte=params.done_from)
    if params.done_to:
        found = found.filter(done_at__date__lte=params.done_to)
    rows = [*tasks.exclude(status=Task.Status.DONE), *found.order_by("-done_at", "-id")[:params.done_limit]]
    return rows, {"done_found": found.count(), "done_count": finished.count()}
