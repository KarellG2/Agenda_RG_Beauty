"""
URL configuration for rg_beauty project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path
from django.views.generic import TemplateView
from agenda import views
from agenda.admin import consulta_django
from agenda.recuperacion import ConfirmarRecuperacion, SolicitarRecuperacion


urlpatterns = [
    path('admin/', admin.site.urls),
    path('base-de-datos-django/', consulta_django.urls),
    path('', views.home, name='home'),
    path('favicon.ico', views.favicon, name='favicon'),
    path('landing_cliente/', views.landing_cliente, name='landing_cliente'),
    path('agendar_cita/', views.agendar_cita, name='agendar_cita'),
    path('ver_citas_cliente/', views.ver_citas_cliente, name='ver_citas_cliente'),
    path('mis-citas/pagar/', views.pagar_cita_cliente, name='pagar_cita_cliente'),
    path('pagos/mercado-pago/webhook/', views.mercado_pago_webhook, name='mercado_pago_webhook'),

    # VISTA ADMIN
    path('editar_cliente/<int:pk>/', views.editar_cliente, name='editar_cliente'),
    path('agendar_cita_admin/', views.agendar_cita_admin, name='agendar_cita_admin'),
    path('vista_administracion/', views.vista_administracion, name='vista_administracion'),
    path('vista_administracion/respaldo/', views.descargar_respaldo, name='descargar_respaldo'),
    path('configuracion/', views.configuracion_admin, name='configuracion_admin'),
    path('configuracion/base-de-datos/', views.confirmar_admin_django, name='confirmar_admin_django'),
    path('configuracion/bloqueos/<int:pk>/quitar/', views.quitar_bloqueo_agenda, name='quitar_bloqueo_agenda'),
    path('mi-disponibilidad/', views.mi_disponibilidad, name='mi_disponibilidad'),
    path('mi-disponibilidad/<int:pk>/quitar/', views.quitar_mi_bloqueo, name='quitar_mi_bloqueo'),
    path('configuracion/respaldos/programar/', views.programar_respaldo, name='programar_respaldo'),
    path('configuracion/respaldos/<int:pk>/', views.descargar_respaldo_programado, name='descargar_respaldo_programado'),
    path('clientes_admin/', views.clientes_admin, name='clientes_admin'),

    # RESERVAS
    path('reservas/<int:pk>/', views.reserva_detalle, name='reserva_detalle'),
    path('reservas/<int:pk>/editar/', views.reserva_editar, name='reserva_editar'),
    path('reservas/<int:pk>/confirmar/', views.pagar_cita_cliente, name='reserva_confirmar_cliente'),
    path('reservas/<int:pk>/eliminar/', views.reserva_eliminar, name='reserva_eliminar'),

    # PROFESIONALES
    path('profesionales_admin/', views.profesionales_admin, name='profesionales_admin'),
    path('profesionales_admin/crear/', views.profesional_crear, name='profesional_crear'),
    path('roles_admin/crear/', views.rol_crear, name='rol_crear'),
    path('profesionales_admin/<int:pk>/editar/', views.profesionales_editar, name='profesionales_editar'),
    path('profesionales_admin/<int:pk>/eliminar/', views.profesional_eliminar, name='profesionales_eliminar'),

   # SERVICIOS
    path('servicios/<int:pk>/foto/', views.servicio_foto, name='servicio_foto'),
    path('servicios_admin/', views.servicios_admin, name='servicios_admin'),
    path('servicios_admin/crear/', views.servicio_crear, name='servicio_crear'),
    path('servicios_admin/<int:pk>/editar/', views.servicio_editar, name='servicio_editar'),
    path('servicios_admin/<int:pk>/eliminar/', views.servicio_eliminar, name='servicio_eliminar'),

    # CATEGORIAS
    path('categorias_servicio/crear/', views.categoria_servicio_crear, name='categoria_servicio_crear'),

    # NOTIFICACIONES
    path('notificaciones_admin/', views.notificaciones_admin, name='notificaciones_admin'),
    path('notificaciones_admin/leer/', views.leer_notificaciones, name='leer_notificaciones'),
    path('tareas/correos/', views.ejecutar_correos_programados, name='ejecutar_correos_programados'),

    # AUDITORIA
    path('auditoria_admin/', views.auditoria_admin, name='auditoria_admin'),

    # ACCESO
    path('acceso_denegado/', views.acceso_denegado, name='acceso_denegado'),
    path('acceso/', views.acceso, name='acceso'),
    path('login/', views.login_view, name='login'),
    path('confirmar-cuenta-profesional/', views.confirmar_cuenta_profesional, name='confirmar_cuenta_profesional'),
    path('recuperar-clave/', SolicitarRecuperacion.as_view(), name='recuperar_clave'),
    path('recuperar-clave/enviada/', TemplateView.as_view(
        template_name='recuperar_clave_estado.html', extra_context={
            'titulo_recuperacion': 'Revisa tu correo',
            'mensaje_recuperacion': 'Si los datos coinciden con una cuenta del equipo, recibirás un enlace para cambiar tu contraseña.',
        },
    ), name='recuperar_clave_enviada'),
    path('recuperar-clave/confirmar/<uidb64>/<token>/', ConfirmarRecuperacion.as_view(), name='recuperar_clave_confirmar'),
    path('recuperar-clave/completa/', TemplateView.as_view(
        template_name='recuperar_clave_estado.html', extra_context={
            'titulo_recuperacion': 'Contraseña actualizada',
            'mensaje_recuperacion': 'Ya puedes iniciar sesión con tu nueva contraseña.',
        },
    ), name='recuperar_clave_completa'),
    path('logout/', views.logout_view, name='logout'),
    path('login_cliente/', views.login_cliente, name='login_cliente'),
    path('codigo_verificacion/', views.verificar_codigo, name='verificar_codigo'),
    # CLIENTE
    path('registro_cliente/', views.registro_cliente, name='registro_cliente'),
    path('mi_cuenta/', views.mi_cuenta, name='mi_cuenta'),
    path('eliminar_cuenta_cliente/', views.eliminar_cuenta_cliente, name='eliminar_cuenta_cliente'),

]
