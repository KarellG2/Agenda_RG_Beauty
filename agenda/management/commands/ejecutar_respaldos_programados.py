from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from agenda.respaldos import finalizar_respaldo, guardar_respaldo_programado, reservar_ejecucion_respaldo


class Command(BaseCommand):
    help = 'Genera el respaldo automático de RG Beauty si ya corresponde.'

    def handle(self, *args, **options):
        ejecucion = reservar_ejecucion_respaldo(timezone.now())
        if ejecucion is None:
            self.stdout.write('No hay respaldos pendientes.')
            return

        try:
            if not settings.RESPALDOS_ALMACENAMIENTO:
                raise CommandError('Falta configurar el almacenamiento privado de respaldos.')
            archivo = guardar_respaldo_programado(ejecucion)
        except Exception:
            finalizar_respaldo(ejecucion)
            raise CommandError('Falló el respaldo programado. Revisa la conexión y el almacenamiento privado.') from None

        finalizar_respaldo(ejecucion, archivo)
        self.stdout.write('Respaldo programado guardado.')
