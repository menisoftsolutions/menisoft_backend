from django.core.management.base import BaseCommand

from accounts.models import Permission

ACTIONS = {'view': 'View', 'add': 'Add', 'edit': 'Edit', 'delete': 'Delete'}

MODULES = {
    'branches': 'Branches',
    'staff': 'Staff',
    'designations': 'Designations',
    'work_types': 'Work types',
    'roles': 'Roles',
    'holidays': 'Holidays',
    'clients': 'Clients',
    'projects': 'Projects',
    'teams': 'Teams',
}

# code: (module, name)
EXTRA = {
    'attendance.view': ('Attendance', 'View all'),
    # without view all, both only for the teams they lead
    'attendance.edit': ('Attendance', 'Correct times'),
    'attendance.otp': ('Attendance', 'Give check-in OTP'),
    # without it, a team lead still sees their own teams' staff
    'staff.view': ('Staff', 'View all'),
    'teams.view': ('Teams', 'View all'),
    'staff.documents': ('Staff', 'See and manage documents'),
    'staff.login': ('Staff', 'Give and remove logins'),
    'clients.login': ('Clients', 'Give and remove portal logins'),
    'projects.team': ('Projects', 'Add and remove team'),
    # Those on a project work on its tasks with none of these.
    'tasks.view': ('Tasks', 'View all'),
    'tasks.edit': ('Tasks', 'Edit and finish any'),
    'tasks.delete': ('Tasks', 'Delete'),
    # one policy for the company: it is only seen and changed
    'leave_policy.view': ('Leave policy', 'View'),
    'leave_policy.edit': ('Leave policy', 'Edit'),
    # Raising a leave request needs no permission: everyone signed in can ask.
    # A team lead sees their own team's without view all, and decides only those without it.
    'leave_approvals.view': ('Leave approvals', 'View all'),
    'leave_approvals.approve': ('Leave approvals', 'Approve and reject'),
    'salary.view': ('Salary', 'See salaries and payslips'),
    'salary.edit': ('Salary', 'Set salaries and change payslips'),
}


class Command(BaseCommand):
    help = 'Add the permissions that are missing. Run it any time; nothing is changed or removed.'

    def handle(self, *args, **options):
        wanted = {
            f'{key}.{action}': (module, name)
            for key, module in MODULES.items() for action, name in ACTIONS.items()
        }
        wanted.update(EXTRA)
        added = 0
        for code, (module, name) in wanted.items():
            _, created = Permission.objects.get_or_create(code=code, defaults={'module': module, 'name': name})
            added += created
        self.stdout.write(f'{added} permissions added.')
