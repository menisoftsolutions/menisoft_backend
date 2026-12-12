from django.db import migrations


def split(apps, schema_editor):
    # it was part of attendance.edit, so those who have that keep it
    Permission = apps.get_model('accounts', 'Permission')
    otp, _ = Permission.objects.get_or_create(
        code='attendance.otp', defaults={'module': 'Attendance', 'name': 'Give check-in OTP'})
    edit = Permission.objects.filter(code='attendance.edit').first()
    if edit:
        otp.roles.add(*edit.roles.all())


class Migration(migrations.Migration):

    dependencies = [('accounts', '0007_leave_approvals_view_all')]

    operations = [migrations.RunPython(split, migrations.RunPython.noop)]
