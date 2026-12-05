import json
from datetime import timedelta
from http.client import HTTPException, HTTPSConnection
from secrets import randbelow
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import CodigoClienteSMS, LimiteDiarioSMS


VIGENCIA = timedelta(minutes=5)
PAUSA_REENVIO = timedelta(minutes=1)
MAX_ENVIOS_NUMERO = 5
MAX_INTENTOS = 5
ERROR_ENVIO = 'No pudimos enviar el código. Intenta de nuevo en unos minutos.'


class ErrorSMS(Exception):
    pass


def modo_consola():
    return settings.SMS_MODO_CONSOLA and settings.DEBUG and not settings.PRODUCCION


def _huella(tipo, valor):
    return salted_hmac(f'rg-beauty.sms.{tipo}', valor, algorithm='sha256').hexdigest()


def _enviar_textbee(telefono, codigo):
    datos = {
        'recipients': [telefono],
        'message': f'RG Beauty: tu código es {codigo}. Vence en 5 minutos. No lo compartas.',
    }
    if settings.TEXTBEE_DEVICE_ID:
        datos['deviceId'] = settings.TEXTBEE_DEVICE_ID
    conexion = HTTPSConnection('api.textbee.dev', timeout=6)
    try:
        conexion.request(
            'POST', '/api/v1/gateway/send-sms', json.dumps(datos),
            {'Content-Type': 'application/json', 'x-api-key': settings.TEXTBEE_API_KEY},
        )
        respuesta = conexion.getresponse()
        if respuesta.status != 200:
            raise ErrorSMS(ERROR_ENVIO)
        resultado = json.loads(respuesta.read(8192))
        if not isinstance(resultado, dict) or not isinstance(resultado.get('data'), dict):
            raise ErrorSMS(ERROR_ENVIO)
        if resultado['data'].get('success') is not True:
            raise ErrorSMS(ERROR_ENVIO)
    except (OSError, HTTPException, ValueError) as error:
        raise ErrorSMS(ERROR_ENVIO) from error
    finally:
        conexion.close()


def _reservar_envio(telefono_hash, referencia, codigo):
    ahora = timezone.now()
    fecha = timezone.localdate(ahora)
    with transaction.atomic():
        _, primer_envio = LimiteDiarioSMS.objects.get_or_create(fecha=fecha)
        limite = LimiteDiarioSMS.objects.select_for_update().get(fecha=fecha)
        if limite.envios >= settings.TEXTBEE_LIMITE_DIARIO:
            raise ErrorSMS(ERROR_ENVIO)
        if primer_envio:
            CodigoClienteSMS.objects.filter(ultimo_envio__lt=ahora - timedelta(days=1)).delete()
            LimiteDiarioSMS.objects.filter(fecha__lt=fecha - timedelta(days=1)).delete()
        estado, _ = CodigoClienteSMS.objects.select_for_update().get_or_create(
            telefono_hash=telefono_hash, defaults={'ventana': ahora},
        )
        if estado.ultimo_envio and ahora - estado.ultimo_envio < PAUSA_REENVIO:
            raise ErrorSMS('Espera un minuto antes de pedir otro código.')
        if ahora - estado.ventana >= timedelta(hours=1):
            estado.ventana = ahora
            estado.envios = 0
        if estado.envios >= MAX_ENVIOS_NUMERO:
            raise ErrorSMS('Alcanzaste el límite de envíos. Intenta más tarde.')
        estado.referencia = referencia
        estado.codigo_hash = _huella('codigo', f'{referencia}:{codigo}')
        estado.vence_en = ahora + VIGENCIA
        estado.ultimo_envio = ahora
        estado.intentos = 0
        estado.envios += 1
        estado.save()
        limite.envios += 1
        limite.save(update_fields=['envios'])


def emitir_codigo(telefono):
    en_consola = modo_consola()
    if not en_consola and not settings.TEXTBEE_API_KEY:
        raise ErrorSMS(ERROR_ENVIO)
    referencia = uuid4()
    codigo = f'{randbelow(1_000_000):06d}'
    telefono_hash = _huella('telefono', telefono)
    _reservar_envio(telefono_hash, referencia, codigo)
    if en_consola:
        print(f'[RG Beauty SMS local] Celular terminado en {telefono[-4:]} · Código {codigo}', flush=True)
        return str(referencia)
    try:
        _enviar_textbee(telefono, codigo)
    except ErrorSMS:
        CodigoClienteSMS.objects.filter(telefono_hash=telefono_hash, referencia=referencia).update(codigo_hash='')
        raise
    return str(referencia)


@transaction.atomic
def consumir_codigo(telefono, referencia, codigo):
    if not referencia:
        return False
    estado = CodigoClienteSMS.objects.select_for_update().filter(
        telefono_hash=_huella('telefono', telefono), referencia=referencia,
    ).first()
    if not estado or not estado.codigo_hash or estado.vence_en <= timezone.now():
        return False
    coincide = constant_time_compare(estado.codigo_hash, _huella('codigo', f'{referencia}:{codigo}'))
    estado.intentos += 1
    if coincide or estado.intentos >= MAX_INTENTOS:
        estado.codigo_hash = ''
    estado.save(update_fields=['intentos', 'codigo_hash'])
    return coincide
