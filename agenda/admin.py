from django.contrib import admin
from .models import *
# Register your models here.


class PanelDjango(admin.AdminSite):
    def has_permission(self, request):
        return super().has_permission(request) and request.user.is_superuser


class ClienteAdmin(admin.ModelAdmin):
    list_display = ('id_cliente', 'nombre_c', 'telefono', 'correo')
    search_fields = ('nombre_c', 'telefono', 'correo')
    list_filter = ('nombre_c', 'telefono', 'correo')
