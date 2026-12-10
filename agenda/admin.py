from django.contrib import admin
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache

from .models import Cliente, PagoAbono, Personal, Reserva, Servicio
from .seguridad_acceso import puede_administrar_django, puede_consultar_django, sesion_django_vigente


class PanelDjango(admin.AdminSite):
    puede_acceder = staticmethod(puede_administrar_django)
    panel_tecnico = True

    def has_permission(self, request):
        return self.puede_acceder(request.user) and sesion_django_vigente(request)

    @method_decorator(never_cache)
    def login(self, request, extra_context=None):
        if request.user.is_authenticated and not self.puede_acceder(request.user):
            return HttpResponseForbidden('No tienes permiso para acceder a este panel.')
        if self.has_permission(request):
            return redirect(f'{self.name}:index')
        ruta = reverse('confirmar_admin_django')
        return redirect(f'{ruta}?panel=administracion' if self.panel_tecnico else ruta)


class ConsultaDjango(PanelDjango):
    puede_acceder = staticmethod(puede_consultar_django)
    panel_tecnico = False
    site_header = 'Base de datos de RG Beauty'
    site_title = 'Base de datos de RG Beauty'
    index_title = 'Consulta de registros'
    site_url = '/configuracion/'


class DatosAgendaAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return self.admin_site.has_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.admin_site.has_permission(request)

    has_add_permission = has_change_permission = has_delete_permission = has_view_permission


consulta_django = ConsultaDjango(name='consulta_django')


class ConsultaModeloAdmin(admin.ModelAdmin):
    actions = None

    def has_module_permission(self, request):
        return self.admin_site.has_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.admin_site.has_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Cliente, site=consulta_django)
class ClienteConsultaAdmin(ConsultaModeloAdmin):
    list_display = ('id_cliente', 'nombre_c', 'telefono', 'correo')
    fields = ('nombre_c', 'telefono', 'correo')
    search_fields = ('nombre_c', 'telefono', 'correo')


@admin.register(Reserva, site=consulta_django)
class ReservaConsultaAdmin(ConsultaModeloAdmin):
    list_display = ('id_reserva', 'id_cliente', 'id_personal', 'fecha', 'hora', 'estado')
    list_filter = ('estado', 'fecha')
    fields = ('id_cliente', 'id_personal', 'id_personal_servicio', 'fecha', 'hora', 'estado', 'id_abono')


@admin.register(Personal, site=consulta_django)
class PersonalConsultaAdmin(ConsultaModeloAdmin):
    list_display = ('nombre', 'id_rol', 'años_experiencia')
    fields = ('nombre', 'id_rol', 'años_experiencia', 'credenciales')
    search_fields = ('nombre',)


@admin.register(Servicio, site=consulta_django)
class ServicioConsultaAdmin(ConsultaModeloAdmin):
    list_display = ('nombre_s', 'categoria')
    fields = ('nombre_s', 'categoria', 'descripcion')
    search_fields = ('nombre_s',)


@admin.register(PagoAbono, site=consulta_django)
class PagoConsultaAdmin(ConsultaModeloAdmin):
    list_display = ('id_abono', 'fecha', 'valor', 'saldo_pagado', 'simulado')
    fields = ('fecha', 'valor', 'saldo_pagado', 'simulado')
