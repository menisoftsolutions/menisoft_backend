"""Who may open a project: anyone with projects.view, its manager and the people on its team."""

from accounts.access import Allow, Forbidden
from projects.models import Project, ProjectMember


def is_member(user, project_id):
    staff = getattr(user, "staff_member", None)
    return bool(staff) and (
        ProjectMember.objects.filter(project_id=project_id, staff=staff).exists()
        or Project.objects.filter(pk=project_id, lead=staff).exists())


class ProjectViewer(Allow):
    """projects.view, or running or being on the team of the project in the URL."""

    def __init__(self):
        super().__init__("projects.view")

    def authenticate(self, request, token):
        user = self.jwt_authenticate(request, token)
        if user.can("projects.view"):
            return user
        match = getattr(request, "resolver_match", None)
        project_id = match.kwargs.get("project_id") if match else None
        if project_id is not None and is_member(user, project_id):
            return user
        raise Forbidden
