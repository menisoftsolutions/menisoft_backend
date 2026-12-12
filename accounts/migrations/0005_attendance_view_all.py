from django.db import migrations


def rename(apps, schema_editor):
    # the same words as staff and teams; correcting times without it covers the teams they lead
    apps.get_model('accounts', 'Permission').objects.filter(code='attendance.view').update(name='View all')


class Migration(migrations.Migration):

    dependencies = [('accounts', '0004_teams_view_all')]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
