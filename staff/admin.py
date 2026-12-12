from django.contrib import admin

from staff.models import StaffMember


@admin.register(StaffMember)
class StaffMemberAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'employee_id', 'job_title', 'branch', 'work_type', 'is_active')
    list_filter = ('is_active', 'branch', 'job_title', 'work_type')
    list_select_related = ('job_title', 'branch', 'work_type')
    search_fields = ('full_name', 'employee_id', 'phone', 'email')
    # private files: the dashboard is where they are seen and changed
    exclude = ('photo', 'user')
