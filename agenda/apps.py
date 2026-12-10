from django.apps import AppConfig, apps
from django.contrib import admin
from django.contrib.admin.apps import AdminConfig


class RGBeautyAdminConfig(AdminConfig):
    default_site = 'agenda.admin.PanelDjango'

    def ready(self):
        super().ready()
        from .admin import DatosAgendaAdmin

        admin.site.register(apps.get_app_config('agenda').get_models(), DatosAgendaAdmin)


class AgendaConfig(AppConfig):
    name = 'agenda'

    def ready(self):
        from . import signals  # noqa: F401
