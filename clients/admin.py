from django.contrib import admin

from clients.models import Client, ClientContact


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'city', 'phone', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name', 'code', 'email', 'phone')


@admin.register(ClientContact)
class ClientContactAdmin(admin.ModelAdmin):
    list_display = ('name', 'client', 'email', 'phone', 'is_owner', 'can_login', 'last_login')
    list_filter = ('can_login', 'is_owner')
    search_fields = ('name', 'email', 'phone', 'client__name')
    # the password is a hash; it is set from the dashboard
    exclude = ('password',)
