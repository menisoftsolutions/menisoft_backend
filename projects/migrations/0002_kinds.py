from django.db import migrations, models


def copy_kind(apps, schema_editor):
    Project = apps.get_model('projects', 'Project')
    for project in Project.objects.all():
        project.kinds = [project.kind]
        project.save(update_fields=['kinds'])


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='kinds',
            field=models.JSONField(default=list),
        ),
        migrations.RunPython(copy_kind, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='project',
            name='kind',
        ),
    ]
