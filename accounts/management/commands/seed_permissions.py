from django.core.management.base import BaseCommand

from accounts.models import Permission

ACTIONS = {'view': 'View', 'add': 'Add', 'edit': 'Edit', 'delete': 'Delete'}

MODULES = {
    'branches': 'Branches',
    'courses': 'Courses & categories',
    'batches': 'Batches',
    'staff': 'Staff',
    'students': 'Students',
    'playschool': 'Toddler admissions',
    'settings': 'Job titles & work types',
    'roles': 'Roles',
    'expenses': 'Expenses & categories',
    'holidays': 'Holidays',
    'assets': 'Assets',
}

# code: (module, name)
EXTRA = {
    'attendance.view': ('Attendance', 'View everyone'),
    'attendance.edit': ('Attendance', 'Correct times'),
    'staff.documents': ('Staff', 'See and manage documents'),
    'staff.login': ('Staff', 'Give and remove logins'),
    'salary.view': ('Salary', 'See salaries and payslips'),
    'salary.edit': ('Salary', 'Set salaries and change payslips'),
    'fees.view': ('Fees', 'See fees and payments'),
    'fees.collect': ('Fees', 'Set the fee on admission and record payments'),
    'fees.edit': ('Fees', 'Change fees and delete payments'),
    # Raising a leave request needs no permission: everyone signed in can ask.
    'leave_approvals.view': ('Leave approvals', "See everyone's requests"),
    'leave_approvals.approve': ('Leave approvals', 'Approve and reject'),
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
