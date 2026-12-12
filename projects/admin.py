from django.contrib import admin

from projects.models import Project


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ('key', 'name', 'client', 'types', 'status', 'deadline', 'is_active')
    list_filter = ('status', 'is_active')
    search_fields = ('key', 'name', 'client__name')

    @admin.display(description='Type')
    def types(self, project):
        return ', '.join(project.kind_labels)
