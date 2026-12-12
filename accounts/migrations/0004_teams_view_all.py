from django.db import migrations


def rename(apps, schema_editor):
    # teams.view now means every team; a team lead sees the teams they lead without it
    apps.get_model('accounts', 'Permission').objects.filter(code='teams.view').update(name='View all')


class Migration(migrations.Migration):

    dependencies = [('accounts', '0003_staff_view_all')]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
