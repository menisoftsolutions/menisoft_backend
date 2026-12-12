from django.db import migrations


def rename(apps, schema_editor):
    # staff.view now means everyone's; a team lead sees their own teams' without it
    apps.get_model('accounts', 'Permission').objects.filter(code='staff.view').update(name='View all')


class Migration(migrations.Migration):

    dependencies = [('accounts', '0002_split_settings_permissions')]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
