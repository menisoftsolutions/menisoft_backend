from django.db import migrations


def rename(apps, schema_editor):
    # the same words as staff, teams and attendance
    apps.get_model('accounts', 'Permission').objects.filter(code='leave_approvals.view').update(name='View all')


class Migration(migrations.Migration):

    dependencies = [('accounts', '0006_projects_team')]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
