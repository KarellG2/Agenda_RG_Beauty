from datetime import timedelta
from gzip import GzipFile
from io import TextIOWrapper
from tempfile import TemporaryFile
from uuid import uuid4

from django.conf import settings
from django.core.files import File
from django.core.files.storage import storages
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import (
    BloqueoAgenda, ConfirmacionProfesional, DiaAgenda, FotoServicio, LecturaNotificaciones, PagoSaldoMercadoPago,
    ProgramacionRespaldo, RespaldoProgramado,
)
from .permisos import es_admin


def puede_descargar_respaldo(usuario):
    return es_admin(usuario)


def contexto_respaldo_navegador(request):
    if puede_descargar_respaldo(request.user) and request.session.session_key:
        clave = salted_hmac('rg-beauty.respaldo-navegador', request.session.session_key).hexdigest()
        return {'clave_sesion_respaldo': clave}
    return {}


def escribir_respaldo(archivo, *, admitir_agenda_anterior=False):
    aislamiento = 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'
    # MySQL aplica el aislamiento a la siguiente transacción y PostgreSQL a la actual.
    if connection.vendor == 'mysql':
        with connection.cursor() as cursor:
            cursor.execute(aislamiento)
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute(aislamiento)
        excluir = [
            'auth.permission', 'agenda.programacionrespaldo', 'agenda.respaldoprogramado',
            'agenda.codigoclientesms', 'agenda.limitediariosms', 'agenda.correoagenda',
        ]
        if admitir_agenda_anterior:
            tablas = set(connection.introspection.table_names())
            migraciones = MigrationRecorder(connection).migration_qs.filter(app='agenda')
            for migracion, modelos in (
                ('0017_bloqueos_agenda', (DiaAgenda, BloqueoAgenda)),
                ('0019_pago_saldo_mercado_pago', (PagoSaldoMercadoPago,)),
                ('0026_foto_servicio', (FotoServicio,)),
                ('0028_confirmacion_profesional', (ConfirmacionProfesional,)),
                ('0030_lectura_notificaciones', (LecturaNotificaciones,)),
            ):
                if tablas.isdisjoint(modelo._meta.db_table for modelo in modelos) and not migraciones.filter(name=migracion).exists():
                    excluir.extend(modelo._meta.label_lower for modelo in modelos)
        with GzipFile(filename='', fileobj=archivo, mode='wb') as comprimido:
            with TextIOWrapper(comprimido, encoding='utf-8') as salida:
                call_command(
                    'dumpdata', 'agenda', 'auth', 'admin',
                    exclude=excluir,
                    use_natural_foreign_keys=True,
                    use_base_manager=True,
                    stdout=salida,
                )


def almacenamiento_respaldos():
    return storages.create_storage(settings.RESPALDOS_ALMACENAMIENTO)


def reservar_ejecucion_respaldo(ahora):
    with transaction.atomic():
        programa, _ = ProgramacionRespaldo.objects.select_for_update().get_or_create(pk=1)
        programa.ultima_revision = ahora
        if (
            not programa.activa or programa.proximo is None or programa.proximo > ahora
            or (programa.reintentar_desde and programa.reintentar_desde > ahora)
            or (programa.iniciada and programa.iniciada > ahora - timedelta(minutes=45))
        ):
            programa.save(update_fields=['ultima_revision'])
            return None
        programa.ejecucion = uuid4()
        programa.iniciada = ahora
        programa.save(update_fields=['ejecucion', 'iniciada', 'ultima_revision'])
        return programa


def finalizar_respaldo(ejecucion, archivo=None):
    ahora = timezone.now()
    with transaction.atomic():
        programa = ProgramacionRespaldo.objects.select_for_update().get(pk=1)
        if programa.ejecucion != ejecucion.ejecucion:
            return

        programa.ejecucion = None
        programa.iniciada = None
        programa.fallo_reciente = archivo is None
        programa.reintentar_desde = None
        if archivo:
            RespaldoProgramado.objects.create(archivo=archivo, fecha=ahora)
            if programa.activa and programa.proximo == ejecucion.proximo:
                programa.proximo = max(ahora, ejecucion.iniciada + timedelta(hours=programa.cada_horas))
        elif programa.activa:
            programa.reintentar_desde = ahora + timedelta(minutes=15)
        programa.save(update_fields=['ejecucion', 'iniciada', 'fallo_reciente', 'reintentar_desde', 'proximo'])


def guardar_respaldo_programado(ejecucion):
    nombre = f'rg-beauty-respaldo-{timezone.localtime(ejecucion.iniciada):%Y%m%d-%H%M%S-%f}.json.gz'
    with TemporaryFile(mode='w+b') as archivo:
        escribir_respaldo(archivo)
        archivo.seek(0)
        return almacenamiento_respaldos().save(nombre, File(archivo))
