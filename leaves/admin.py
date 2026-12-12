from django.contrib import admin

from leaves.models import LeaveRequest


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ('user', 'kind', 'start_date', 'end_date', 'status', 'created_at')
    list_filter = ('kind', 'status')
    list_select_related = ('user',)
    search_fields = ('user__name', 'user__email', 'reason')
    # private files: the dashboard is where they are seen
    exclude = ('document',)
