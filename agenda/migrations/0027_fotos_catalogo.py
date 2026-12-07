from pathlib import Path

from django.db import migrations
from django.utils.text import slugify


def agregar_fotos(apps, schema_editor):
    servicio = apps.get_model('agenda', 'Servicio')
    foto = apps.get_model('agenda', 'FotoServicio')
    base = schema_editor.connection.alias
    carpeta = Path(__file__).resolve().parent.parent / 'assets' / 'fotos_catalogo'
    archivos = {
        'corte-de-pelo', 'diseno-de-unas', 'hidratacion-facial', 'lifting-de-pestanas',
        'limpieza-facial', 'manicure-de-pies', 'manicure-permanente', 'masaje-de-espalda',
        'masaje-de-relajacion', 'mascara-facial', 'pedicure-spa', 'perfilado-de-cejas',
    }
    servicios_sin_foto = servicio.objects.using(base).filter(foto__isnull=True).values_list('pk', 'nombre_s')
    for pk, nombre in servicios_sin_foto:
        nombre_archivo = slugify(nombre)
        if nombre_archivo in archivos:
            foto.objects.using(base).get_or_create(
                servicio_id=pk, defaults={'imagen': (carpeta / f'{nombre_archivo}.jpg').read_bytes},
            )


class Migration(migrations.Migration):
    dependencies = [('agenda', '0026_foto_servicio')]

    operations = [migrations.RunPython(agregar_fotos, migrations.RunPython.noop)]
