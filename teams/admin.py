from django.contrib import admin

from teams.models import Team


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ('name', 'lead', 'is_active')
    filter_horizontal = ('members',)
    search_fields = ('name',)
