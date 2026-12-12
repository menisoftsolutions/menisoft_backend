from django.contrib import admin

from holiday_calendar.models import Holiday


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ('date', 'name', 'source', 'edited', 'is_removed')
    list_filter = ('source', 'is_removed')
    search_fields = ('name',)
