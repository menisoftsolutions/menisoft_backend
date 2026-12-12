from django.db import migrations


def split(apps, schema_editor):
    # it was part of projects.edit, so those who have that keep it
    Permission = apps.get_model('accounts', 'Permission')
    team, _ = Permission.objects.get_or_create(
        code='projects.team', defaults={'module': 'Projects', 'name': 'Add and remove team'})
    edit = Permission.objects.filter(code='projects.edit').first()
    if edit:
        team.roles.add(*edit.roles.all())


class Migration(migrations.Migration):

    dependencies = [('accounts', '0005_attendance_view_all')]

    operations = [migrations.RunPython(split, migrations.RunPython.noop)]
