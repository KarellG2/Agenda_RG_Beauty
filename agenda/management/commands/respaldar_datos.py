from pathlib import Path
from tempfile import NamedTemporaryFile

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from django.utils import timezone

from agenda.respaldos import escribir_respaldo


class Command(BaseCommand):
    help = 'Guarda una copia comprimida de los datos de RG Beauty en la carpeta indicada.'

    def add_arguments(self, parser):
        parser.add_argument('carpeta', type=Path)

    def handle(self, *args, **options):
        carpeta = options['carpeta'].expanduser()
        nombre = f'rg-beauty-respaldo-{timezone.localtime():%Y%m%d-%H%M%S-%f}.json.gz'
        destino = carpeta / nombre
        temporal = None
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=carpeta, prefix='.rg-respaldo-', delete=False) as archivo:
                temporal = Path(archivo.name)
                escribir_respaldo(archivo, admitir_agenda_anterior=True)
            temporal.replace(destino)
        except (CommandError, DatabaseError, OSError):
            raise CommandError('No se pudo generar el respaldo. Revisa la conexión y la carpeta de destino.') from None
        finally:
            if temporal is not None:
                temporal.unlink(missing_ok=True)

        self.stdout.write(str(destino.resolve()))
