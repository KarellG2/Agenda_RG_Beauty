from django.apps import AppConfig
from django.contrib.admin.apps import AdminConfig


class RGBeautyAdminConfig(AdminConfig):
    default_site = 'agenda.admin.PanelDjango'


class AgendaConfig(AppConfig):
    name = 'agenda'

    def ready(self):
        from . import signals  # noqa: F401
