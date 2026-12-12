"""Custom roles. The permissions themselves are kept in Django admin."""

from django.db.models import Count, ProtectedError
from ninja import Query, Router

from accounts.access import Allow, Forbidden
from accounts.models import Permission, Role
from accounts.schemas import PermissionListOut, RoleIn, RoleListOut, RoleResponse
from core.lists import list_response
from core.responses import error, success
from core.schemas import ListParams

router = Router(tags=["Roles"], auth=Allow())

NOT_FOUND = "Role not found."


def _roles():
    return Role.objects.annotate(user_count=Count("users", distinct=True)).prefetch_related("permissions")


def _save(request, role, payload):
    """Save the role, or return why it can't be."""
    # nobody can hand out more access than they have
    if not request.auth.can_all(payload.permissions) or (role.pk and not request.auth.can_all(role.codes)):
        raise Forbidden("You can only manage roles with access you have yourself.")
    if Role.objects.filter(name__iexact=payload.name).exclude(pk=role.pk).exists():
        return "A role with this name already exists."
    role.name, role.description, role.is_active = payload.name, payload.description, payload.is_active
    role.save()
    role.permissions.set(Permission.objects.filter(code__in=payload.permissions))
    return None


@router.get("", auth=Allow("roles.view", "staff.login"), response={200: RoleListOut})
def list_roles(request, params: Query[ListParams]):
    return 200, list_response("Roles fetched.", _roles(), params, ["name", "description"])


@router.get("/permissions", auth=Allow("roles.view"), response={200: PermissionListOut})
def list_permissions(request):
    return 200, success("Permissions fetched.", list(Permission.objects.all()))


@router.post("", auth=Allow("roles.add"), response={201: RoleResponse, 400: RoleResponse})
def create_role(request, payload: RoleIn):
    role = Role()
    problem = _save(request, role, payload)
    if problem:
        return 400, error(problem)
    return 201, success("Role created.", _roles().get(pk=role.pk))


@router.put(
    "/{int:role_id}", auth=Allow("roles.edit"),
    response={200: RoleResponse, 400: RoleResponse, 404: RoleResponse},
)
def update_role(request, role_id: int, payload: RoleIn):
    role = Role.objects.filter(pk=role_id).first()
    if role is None:
        return 404, error(NOT_FOUND)
    problem = _save(request, role, payload)
    if problem:
        return 400, error(problem)
    return 200, success("Role updated.", _roles().get(pk=role.pk))


@router.delete(
    "/{int:role_id}", auth=Allow("roles.delete"),
    response={200: RoleResponse, 400: RoleResponse, 404: RoleResponse},
)
def delete_role(request, role_id: int):
    role = Role.objects.filter(pk=role_id).first()
    if role is None:
        return 404, error(NOT_FOUND)
    if not request.auth.can_all(role.codes):
        raise Forbidden("You can only manage roles with access you have yourself.")
    try:
        role.delete()
    except ProtectedError:
        return 400, error("Staff still have this role. Give them another one first.")
    return 200, success("Role deleted.")
