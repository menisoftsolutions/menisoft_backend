from ninja import NinjaAPI
from ninja.errors import AuthenticationError, Throttled, ValidationError
from ninja_jwt.exceptions import AuthenticationFailed

from accounts.access import Forbidden
from accounts.role_views import router as roles_router
from accounts.views import router as auth_router
from attendance.views import router as attendance_router
from branches.views import router as branches_router
from clients.portal_views import router as portal_router
from clients.views import router as clients_router
from core.responses import error
from core.views import router as core_router
from holiday_calendar.views import router as holidays_router
from leaves.views import approvals_router as leave_approvals_router
from leaves.views import policy_router as leave_policy_router
from leaves.views import router as leave_requests_router
from notifications.views import router as notifications_router
from overview.views import router as overview_router
from projects.views import router as projects_router
from salary.views import router as salary_router
from staff.views import router as staff_router
from staff_setup.views import router as staff_setup_router
from tasks.portal_views import router as portal_tasks_router
from tasks.views import router as tasks_router
from teams.views import router as teams_router

api_v1 = NinjaAPI(
    title="Menisoft Backend API",
    version="1.0.0",
    docs_url="/docs",
    urls_namespace="api-v1",
)

api_v1.add_router("/core", core_router)
api_v1.add_router("/auth", auth_router)
api_v1.add_router("/overview", overview_router)
api_v1.add_router("/roles", roles_router)
api_v1.add_router("/branches", branches_router)
api_v1.add_router("/staff-setup", staff_setup_router)
api_v1.add_router("/staff", staff_router)
api_v1.add_router("/attendance", attendance_router)
api_v1.add_router("/holidays", holidays_router)
api_v1.add_router("/salary", salary_router)
api_v1.add_router("/leave-requests", leave_requests_router)
api_v1.add_router("/leave-approvals", leave_approvals_router)
api_v1.add_router("/leave-policy", leave_policy_router)
api_v1.add_router("/notifications", notifications_router)
api_v1.add_router("/clients", clients_router)
api_v1.add_router("/projects", projects_router)
api_v1.add_router("/tasks", tasks_router)
api_v1.add_router("/teams", teams_router)
api_v1.add_router("/portal", portal_router)
api_v1.add_router("/portal", portal_tasks_router)


@api_v1.exception_handler(ValidationError)
def on_validation_error(request, exc):
    """A malformed body still answers in the envelope; the per-field detail goes under `data`."""
    return api_v1.create_response(
        request,
        error("Please correct the errors and try again.", exc.errors),
        status=422,
    )


@api_v1.exception_handler(AuthenticationError)
@api_v1.exception_handler(AuthenticationFailed)
def on_authentication_failed(request, exc):
    """No token, or one the server will not accept; the admin panel turns this into a refresh."""
    return api_v1.create_response(
        request,
        error("Your session has ended. Please sign in again."),
        status=401,
    )


@api_v1.exception_handler(Forbidden)
def on_forbidden(request, exc):
    """Signed in, but their role does not allow it."""
    return api_v1.create_response(request, error(exc.message), status=403)


@api_v1.exception_handler(Throttled)
def on_throttled(request, exc):
    return api_v1.create_response(request, error("Too many tries. Wait a minute and try again."), status=429)
