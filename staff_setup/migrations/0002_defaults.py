from django.db import migrations

JOB_TITLES = {
    'CEO': 'Chief Executive Officer: leads the company.',
    'CTO': 'Chief Technology Officer: leads technology and engineering.',
    'Manager': 'Runs a team or a department.',
    'Project Manager': 'Plans projects, keeps them on time and talks to clients.',
    'Software Developer': 'Builds and maintains websites, apps and software.',
    'UI/UX Designer': 'Designs screens, flows and the look of products.',
    'Quality Analyst': 'Tests software and makes sure it works before release.',
    'HR Executive': 'Hiring, staff records, attendance and leave.',
}
# name: (description, asks for working days)
WORK_TYPES = {
    'Full Time': ('Works every working day at the office.', False),
    'Part Time': ('Works on set days only; the staff form asks which.', True),
    'Work from home': ('Works remotely and checks in from home.', False),
}


def add_defaults(apps, schema_editor):
    JobTitle = apps.get_model('staff_setup', 'JobTitle')
    WorkType = apps.get_model('staff_setup', 'WorkType')
    for name, description in JOB_TITLES.items():
        JobTitle.objects.get_or_create(name=name, defaults={'description': description})
    for name, (description, asks_days) in WORK_TYPES.items():
        WorkType.objects.get_or_create(name=name, defaults={'description': description, 'asks_days': asks_days})


class Migration(migrations.Migration):

    dependencies = [
        ('staff_setup', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(add_defaults, migrations.RunPython.noop),
    ]
