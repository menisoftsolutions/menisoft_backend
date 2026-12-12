from django.db import migrations

# settings.* covered designations, work types and the leave policy; each gets its own now
SPLIT = {
    'view': [('designations.view', 'Designations', 'View'), ('work_types.view', 'Work types', 'View'),
             ('leave_policy.view', 'Leave policy', 'View')],
    'add': [('designations.add', 'Designations', 'Add'), ('work_types.add', 'Work types', 'Add')],
    'edit': [('designations.edit', 'Designations', 'Edit'), ('work_types.edit', 'Work types', 'Edit'),
             ('leave_policy.edit', 'Leave policy', 'Edit')],
    'delete': [('designations.delete', 'Designations', 'Delete'), ('work_types.delete', 'Work types', 'Delete')],
}


def split(apps, schema_editor):
    Permission = apps.get_model('accounts', 'Permission')
    for action, targets in SPLIT.items():
        old = Permission.objects.filter(code=f'settings.{action}').first()
        roles = list(old.roles.all()) if old else []
        for code, module, name in targets:
            new, _ = Permission.objects.get_or_create(code=code, defaults={'module': module, 'name': name})
            new.roles.add(*roles)
        if old:
            old.delete()


class Migration(migrations.Migration):

    dependencies = [('accounts', '0001_initial')]

    operations = [migrations.RunPython(split, migrations.RunPython.noop)]
