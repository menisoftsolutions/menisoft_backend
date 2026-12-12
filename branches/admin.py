from django.contrib import admin

from branches.models import Branch


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'phone', 'grace_minutes', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name', 'code')
