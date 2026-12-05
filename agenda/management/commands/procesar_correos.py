from django.core.management.base import BaseCommand

from agenda.correos import correo_disponible, procesar_correos


class Command(BaseCommand):
    help = 'Programa recordatorios y envía los correos pendientes.'

    def handle(self, *args, **options):
        if not correo_disponible():
            self.stdout.write(self.style.WARNING('Configura las credenciales de correo antes de procesar los envíos.'))
            return
        enviados = procesar_correos()
        self.stdout.write(f'Correos aceptados: {enviados}.')
