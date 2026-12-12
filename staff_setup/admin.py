from django.contrib import admin

from staff_setup.models import JobTitle, WorkType


@admin.register(JobTitle, WorkType)
class StaffOptionAdmin(admin.ModelAdmin):
    list_display = ('name', 'description', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name',)
