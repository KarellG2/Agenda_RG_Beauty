import hashlib
import hmac
import json
import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import PagoAbono, PagoSaldoMercadoPago, Reserva
from .utility import registrar_pago_reserva
from . import correos

logger = logging.getLogger(__name__)


class MercadoPagoError(Exception):
    pass


def disponible():
    url = urlsplit(settings.MERCADO_PAGO_PUBLIC_URL)
    return bool(
        settings.MERCADO_PAGO_ACTIVO
        and settings.MERCADO_PAGO_ACCESS_TOKEN
        and settings.MERCADO_PAGO_WEBHOOK_SECRET
        and url.scheme == 'https'
        and url.hostname
        and not (url.username or url.password or url.query or url.fragment)
    )


def _api(ruta, contenido=None, *, metodo=None):
    solicitud = Request(
        'https://api.mercadopago.com' + ruta,
        data=json.dumps(contenido).encode() if contenido is not None else None,
        method=metodo,
        headers={
            'Authorization': f'Bearer {settings.MERCADO_PAGO_ACCESS_TOKEN}',
            'Content-Type': 'application/json',
        },
    )
    try:
        with urlopen(solicitud, timeout=8) as respuesta:
            datos = json.load(respuesta, parse_float=Decimal)
    except (URLError, TimeoutError, ValueError) as error:
        raise MercadoPagoError('Mercado Pago no respondió correctamente.') from error
    if not isinstance(datos, dict):
        raise MercadoPagoError('Mercado Pago devolvió una respuesta inesperada.')
    return datos


def crear_checkout(reserva):
    importe, enlace, _ = _crear_preferencia(
        reserva, str(reserva.referencia_mercado_pago), reserva.importe_pago_solicitado, reserva.etiqueta_pago,
        reserva.vence_confirmacion or _vencimiento_reserva(reserva),
    )
    return importe, enlace


def checkout_saldo(reserva):
    vencimiento = _vencimiento_reserva(reserva)
    checkout = PagoSaldoMercadoPago.objects.filter(abono_id=reserva.id_abono_id).first()
    if checkout:
        if checkout.vence_en != vencimiento:
            # Mantiene la misma preferencia y referencia tras un cambio de hora.
            ruta = '/checkout/preferences/' + quote(checkout.preferencia_id, safe='')
            _api(ruta, _vigencia_preferencia(vencimiento), metodo='PUT')
            checkout.vence_en = vencimiento
            checkout.save(update_fields=['vence_en'])
        return checkout.enlace

    referencia = uuid4()
    saldo = reserva.saldo_restante
    importe, enlace, preferencia_id = _crear_preferencia(
        reserva, f'saldo-{referencia}', saldo, 'Saldo de la cita', vencimiento,
    )
    if not isinstance(preferencia_id, str) or not 0 < len(preferencia_id) <= 100:
        raise MercadoPagoError('Mercado Pago no devolvió el identificador de la preferencia.')
    PagoSaldoMercadoPago.objects.create(
        abono_id=reserva.id_abono_id, referencia=referencia, preferencia_id=preferencia_id,
        enlace=enlace, vence_en=vencimiento, saldo=saldo, importe=importe,
    )
    return enlace


def _vencimiento_reserva(reserva):
    return timezone.make_aware(datetime.combine(reserva.fecha, reserva.hora))


def _vigencia_preferencia(vencimiento):
    return {
        'expires': True,
        'expiration_date_from': timezone.localtime().isoformat(timespec='milliseconds'),
        'expiration_date_to': vencimiento.isoformat(timespec='milliseconds'),
    }


def _crear_preferencia(reserva, referencia, monto, etiqueta, vencimiento):
    importe = monto.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    if importe <= 0:
        raise MercadoPagoError('El importe no se puede cobrar en línea.')

    base = settings.MERCADO_PAGO_PUBLIC_URL
    retorno = base + reverse('ver_citas_cliente')
    respuesta = _api('/checkout/preferences', {
        'external_reference': referencia,
        'items': [{
            'title': f'{etiqueta} · {reserva.id_personal_servicio.id_servicio.nombre_s}'[:120],
            'currency_id': 'CLP',
            'quantity': 1,
            'unit_price': int(importe),
        }],
        'back_urls': {estado: retorno for estado in ('success', 'failure', 'pending')},
        'notification_url': base + reverse('mercado_pago_webhook') + '?source_news=webhooks',
        **_vigencia_preferencia(vencimiento),
    })
    campo_enlace = 'sandbox_init_point' if settings.MERCADO_PAGO_ACCESS_TOKEN.startswith('TEST-') else 'init_point'
    enlace = respuesta.get(campo_enlace, '')
    if not isinstance(enlace, str):
        raise MercadoPagoError('Mercado Pago no devolvió un enlace de pago válido.')
    url = urlsplit(enlace)
    if url.scheme != 'https' or url.netloc not in {
        'www.mercadopago.cl', 'sandbox.mercadopago.cl', 'www.mercadopago.com', 'sandbox.mercadopago.com',
    } or len(enlace) > 500:
        raise MercadoPagoError('Mercado Pago no devolvió un enlace de pago válido.')
    return importe, enlace, respuesta.get('id')


def firma_valida(request, pago_id):
    firma = dict(
        parte.strip().split('=', 1)
        for parte in request.headers.get('x-signature', '').split(',')
        if '=' in parte
    )
    request_id = request.headers.get('x-request-id')
    ts = firma.get('ts')
    valor = firma.get('v1', '')
    if not request_id or not ts or len(valor) != 64 or not valor.isascii():
        return False
    mensaje = f'id:{pago_id};request-id:{request_id};ts:{ts};'
    esperada = hmac.new(
        settings.MERCADO_PAGO_WEBHOOK_SECRET.encode(), mensaje.encode(), hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(esperada, valor)


def verificar_pago(pago_id):
    pago = _api(f'/v1/payments/{pago_id}')
    if pago.get('status') != 'approved' or pago.get('currency_id') != 'CLP':
        return
    if str(pago.get('id')) != pago_id:
        return
    referencia_externa = str(pago.get('external_reference', ''))
    try:
        referencia = UUID(referencia_externa.removeprefix('saldo-'))
        importe = Decimal(str(pago.get('transaction_amount')))
    except (ValueError, InvalidOperation):
        return
    if not importe.is_finite() or importe <= 0:
        return

    if referencia_externa.startswith('saldo-'):
        _registrar_saldo(referencia, importe, pago_id)
        return

    with transaction.atomic():
        reserva = Reserva.objects.select_for_update().filter(referencia_mercado_pago=referencia).first()
        if not reserva or importe != reserva.importe_mercado_pago:
            return
        if reserva.id_abono_id:
            if reserva.id_abono.pago_mercado_pago != pago_id:
                logger.warning('Pago adicional de Mercado Pago %s para la reserva %s', pago_id, reserva.pk)
            return
        if reserva.confirmacion_vencida:
            reserva.estado = 'cancelado'
            logger.warning('Pago recibido fuera del plazo para la reserva %s. Revisar devolución.', reserva.pk)
        reserva.id_abono = PagoAbono.objects.create(
            valor=importe,
            fecha=timezone.localdate(),
            pago_mercado_pago=pago_id,
        )
        if reserva.estado != 'cancelado':
            reserva.estado = 'confirmado'
        reserva.save(update_fields=['id_abono', 'estado'])
        registrar_pago_reserva(reserva, importe)
        correos.encolar_pago(reserva)


def _registrar_saldo(referencia, importe, pago_id):
    checkout = PagoSaldoMercadoPago.objects.filter(referencia=referencia).first()
    if checkout is None or checkout.importe != importe:
        return
    with transaction.atomic():
        abono = PagoAbono.objects.select_for_update().get(pk=checkout.abono_id)
        checkout.refresh_from_db(fields=['pago_mercado_pago'])
        if checkout.pago_mercado_pago == pago_id or abono.pago_mercado_pago == pago_id:
            return
        if checkout.pago_mercado_pago:
            logger.warning('Pago adicional de Mercado Pago %s para el saldo del abono %s', pago_id, abono.pk)
            return

        checkout.pago_mercado_pago = pago_id
        checkout.save(update_fields=['pago_mercado_pago'])
        abono.saldo_pagado += checkout.saldo
        abono.save(update_fields=['saldo_pagado'])
        reserva = Reserva.objects.filter(id_abono_id=abono.pk).first()
        if reserva:
            reserva.id_abono = abono
            registrar_pago_reserva(reserva, importe, saldo=True)
            correos.encolar_pago(reserva, saldo=True, monto=importe)
