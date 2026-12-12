from django.contrib import admin

from attendance.models import Attendance


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('staff', 'date', 'check_in', 'check_out', 'mode', 'branch')
    list_filter = ('mode', 'branch', 'date')
    search_fields = ('staff__full_name', 'staff__employee_id')
    # private files: the dashboard is where they are seen
    exclude = ('in_photo', 'out_photo')
