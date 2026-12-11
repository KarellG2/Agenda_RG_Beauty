import base64
import json
import logging
from datetime import UTC, datetime, time, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import default
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urljoin

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .invitaciones import puede_confirmar_profesional, token_invitacion
from .models import ConfiguracionCorreos, CorreoAgenda, Reserva
from .permisos import GRUPO_ASISTENTES, es_profesional, grupo_acceso
from .utility import registrar_accion_reserva


logger = logging.getLogger(__name__)
Evento = CorreoAgenda.Evento
Estado = CorreoAgenda.Estado
EVENTOS_DE_CUENTA = (Evento.PRUEBA, Evento.RECUPERACION, Evento.INVITACION)
ERRORES_CONEXION = (OSError, HTTPException, ValueError)
LOGO_CORREO = Path(__file__).resolve().parent / 'static' / 'assets' / 'Icon.png'
CAMPOS_CITA = ('Servicio', 'Profesional', 'Fecha', 'Hora')
CAMPOS_PAGO = ('Monto pendiente', 'Monto pagado', 'Saldo restante')


class ErrorCorreo(Exception):
    def __init__(self, detalle, *, reintentable=False, incierto=False):
        super().__init__(detalle)
        self.reintentable = reintentable
        self.incierto = incierto


def correo_disponible():
    if not settings.PRODUCCION:
        return True
    if not all((settings.GMAIL_CLIENT_ID, settings.GMAIL_CLIENT_SECRET, settings.GMAIL_REFRESH_TOKEN)):
        return False
    try:
        validate_email(settings.GMAIL_REMITENTE)
    except ValidationError:
        return False
    return True


def puede_recuperar_clave(usuario):
    return (
        usuario.is_active and usuario.has_usable_password() and bool(usuario.email)
        and (es_profesional(usuario) or grupo_acceso(usuario) == GRUPO_ASISTENTES)
    )


def _post_https(host, ruta, cuerpo, headers, *, leer_respuesta=False):
    conexion = HTTPSConnection(host, timeout=4)
    try:
        conexion.request('POST', ruta, cuerpo, headers)
        respuesta = conexion.getresponse()
        contenido = respuesta.read(8192) if leer_respuesta and respuesta.status == 200 else b''
        return respuesta.status, contenido
    finally:
        conexion.close()


def _token_gmail(*, renovar=False):
    credenciales = {
        'client_id': settings.GMAIL_CLIENT_ID,
        'client_secret': settings.GMAIL_CLIENT_SECRET,
        'refresh_token': settings.GMAIL_REFRESH_TOKEN,
        'grant_type': 'refresh_token',
    }
    cuerpo = urlencode(credenciales)
    clave = 'gmail:acceso:' + sha256(cuerpo.encode()).hexdigest()
    if not renovar and (token := cache.get(clave)):
        return token
    try:
        estado, respuesta = _post_https('oauth2.googleapis.com', '/token', cuerpo, {
            'Content-Type': 'application/x-www-form-urlencoded',
        }, leer_respuesta=True)
        if estado != 200:
            raise ErrorCorreo(f'Google rechazó la renovación OAuth (HTTP {estado}).',
                              reintentable=estado == 429 or estado >= 500)
        datos = json.loads(respuesta)
        token = datos['access_token']
        duracion = int(datos['expires_in'])
        if not isinstance(token, str) or not token or duracion <= 0:
            raise ValueError
    except (*ERRORES_CONEXION, KeyError, TypeError):
        raise ErrorCorreo('Google no devolvió un token de acceso válido.', reintentable=True) from None
    if duracion > 60:
        cache.set(clave, token, duracion - 60)
    return token


def _html_correo(asunto, mensaje, *, evento, logo, enlace_privado):
    parrafos = []
    datos = {}
    for linea in mensaje.splitlines():
        etiqueta, separador, valor = linea.partition(': ')
        if separador and etiqueta in CAMPOS_PAGO:
            datos[etiqueta] = valor.removesuffix('.')
        elif separador and etiqueta in CAMPOS_CITA:
            datos[etiqueta] = valor
        elif linea and linea != enlace_privado:
            parrafos.append(linea)

    enlace = ''
    boton = ''
    if enlace_privado:
        enlace = enlace_privado
        boton = 'Confirmar cuenta y entrar' if evento == Evento.INVITACION else 'Cambiar contraseña'
    elif evento not in EVENTOS_DE_CUENTA:
        enlace = urljoin(settings.CORREOS_URL_PUBLICA, reverse('ver_citas_cliente'))
        boton = 'Ver mis citas'

    return render_to_string('correos/notificacion.html', {
        'titulo': asunto.removesuffix(' | RG Beauty'),
        'logo': logo,
        'parrafos': parrafos,
        'cita': [(campo, datos[campo]) for campo in CAMPOS_CITA if campo in datos],
        'montos': [(campo, datos[campo]) for campo in CAMPOS_PAGO if campo in datos],
        'enlace': enlace,
        'boton': boton,
    })


def _enviar(asunto, mensaje, destinatario, correo_id, *, evento, enlace_privado=''):
    if not settings.PRODUCCION:
        logo = urljoin(settings.CORREOS_URL_PUBLICA, static('assets/Icon.png'))
        html = _html_correo(asunto, mensaje, evento=evento, logo=logo, enlace_privado=enlace_privado)
        return send_mail(
            asunto, mensaje, 'RG Beauty <avisos@rg-beauty.invalid>', [destinatario], html_message=html,
        ) == 1

    correo = EmailMessage(policy=default.clone(linesep='\r\n'))
    correo['From'] = Address(display_name='RG Beauty', addr_spec=settings.GMAIL_REMITENTE)
    correo['To'] = Address(addr_spec=destinatario)
    correo['Subject'] = asunto
    correo['Message-ID'] = f'<{correo_id}@{settings.GMAIL_REMITENTE.rsplit("@", 1)[1]}>'
    correo.set_content(mensaje)
    logo_id = f'logo-{correo_id}@rg-beauty'
    html = _html_correo(asunto, mensaje, evento=evento, logo=f'cid:{logo_id}', enlace_privado=enlace_privado)
    correo.add_alternative(html, subtype='html')
    correo.get_payload()[-1].add_related(
        LOGO_CORREO.read_bytes(), maintype='image', subtype='png', cid=f'<{logo_id}>', disposition='inline',
    )
    cuerpo = json.dumps({'raw': base64.urlsafe_b64encode(correo.as_bytes()).decode('ascii')})
    for renovar in (False, True):
        token = _token_gmail(renovar=renovar)
        try:
            estado, _ = _post_https('gmail.googleapis.com', '/gmail/v1/users/me/messages/send', cuerpo, {
                'Authorization': f'Bearer {token}', 'Content-Type': 'application/json',
            })
        except ERRORES_CONEXION:
            raise ErrorCorreo('Gmail no confirmó si aceptó el correo.', incierto=True) from None
        if estado != 401:
            break
    if 200 <= estado < 300:
        return True
    raise ErrorCorreo(f'Gmail respondió HTTP {estado}.', reintentable=estado == 429, incierto=estado >= 500)


def _clp(valor):
    return f'${valor:,.2f}'.translate(str.maketrans(',.', '.,')) + ' CLP'


def _datos_cita(reserva):
    hora = reserva.hora if isinstance(reserva.hora, str) else reserva.hora.strftime('%H:%M')
    servicio = ' '.join(reserva.id_personal_servicio.id_servicio.nombre_s.splitlines())
    profesional = ' '.join(reserva.id_personal.nombre.splitlines())
    return (
        f'Servicio: {servicio}\n'
        f'Profesional: {profesional}\n'
        f'Fecha: {reserva.fecha:%d/%m/%Y}\n'
        f'Hora: {hora}'
    )


def _clave_recordatorio(reserva):
    return f'recordatorio:{reserva.pk}:{reserva.fecha}:{reserva.hora}:{reserva.id_personal_servicio_id}'


def encolar_cita(reserva, evento, *, monto=None, clave=None, inmediato=True, configuracion=None):
    if evento in (Evento.RESERVA, Evento.REAGENDAMIENTO) and not reserva.recordatorio_habilitado:
        Reserva.objects.filter(pk=reserva.pk).update(recordatorio_habilitado=True)
        reserva.recordatorio_habilitado = True
    configuracion = configuracion if configuracion is not None else ConfiguracionCorreos.actual()
    enviar_correo = configuracion.activa and evento in configuracion.eventos and bool(reserva.id_cliente.correo)
    if not enviar_correo and evento != Evento.CANCELACION:
        return
    saldo = max(reserva.saldo_restante if reserva.id_abono_id else reserva.precio_cita, 0)
    cuerpo = {
        Evento.RESERVA: f'Tu reserva quedó registrada.\nMonto pendiente: {_clp(saldo)}.',
        Evento.ABONO: f'Registramos tu abono.\nMonto pagado: {_clp(monto or 0)}\nSaldo restante: {_clp(saldo)}',
        Evento.TOTAL: f'Registramos tu pago total.\nMonto pagado: {_clp(monto or 0)}\nSaldo restante: {_clp(saldo)}',
        Evento.SALDO: f'Registramos el pago del saldo.\nMonto pagado: {_clp(monto or 0)}\nSaldo restante: {_clp(saldo)}',
        Evento.CANCELACION: 'Tu cita fue cancelada.',
        Evento.REAGENDAMIENTO: 'Tu cita fue reagendada. Estos son los datos actualizados.',
        Evento.RECORDATORIO: 'Te recordamos tu próxima cita en RG Beauty.',
    }[evento]
    if evento == Evento.RESERVA and reserva.aviso_confirmacion:
        cuerpo += f'\n{reserva.aviso_confirmacion}'
    if evento in (Evento.ABONO, Evento.TOTAL) and reserva.estado != 'cancelado':
        cuerpo += '\nTu cita está confirmada.'
    if evento == Evento.SALDO and saldo == 0:
        cuerpo += '\nTu reserva quedó totalmente pagada.'
    valores = {
        'cliente': reserva.id_cliente, 'reserva': reserva, 'evento': evento,
        'asunto': f'{Evento(evento).label} | RG Beauty',
        'mensaje': f'{cuerpo}\n\n{_datos_cita(reserva)}',
    }
    if not enviar_correo:
        valores.update(estado=Estado.DESCARTADO, detalle_error='Cancelación registrada sin envío de correo.')
    if clave:
        correo, creado = CorreoAgenda.objects.get_or_create(clave=clave, defaults=valores)
        if not creado:
            return
    else:
        correo = CorreoAgenda.objects.create(**valores)
    if enviar_correo and inmediato and not settings.PRODUCCION:
        transaction.on_commit(lambda: procesar_correo(correo.pk), robust=True)


def encolar_pago(reserva, *, saldo=False, monto=None):
    if reserva.id_abono.simulado and settings.PRODUCCION:
        return
    if saldo:
        evento = Evento.SALDO
    elif reserva.modalidad_pago == Reserva.ModalidadPago.TOTAL or reserva.saldo_restante <= 0:
        evento = Evento.TOTAL
    else:
        evento = Evento.ABONO
    importe = reserva.id_abono.valor if monto is None else monto
    encolar_cita(reserva, evento, monto=importe, clave=f'pago:{reserva.id_abono_id}:{int(saldo)}')


def encolar_recuperacion(usuario):
    if not correo_disponible():
        return
    with transaction.atomic():
        usuario = get_user_model().objects.select_for_update().filter(pk=usuario.pk).first()
        if usuario is None or not puede_recuperar_clave(usuario):
            return
        if CorreoAgenda.objects.filter(
            usuario=usuario, evento=Evento.RECUPERACION, creado__gte=timezone.now() - timedelta(minutes=10),
        ).exists():
            return
        correo = CorreoAgenda.objects.create(usuario=usuario, evento=Evento.RECUPERACION)
        transaction.on_commit(lambda: procesar_correo(correo.pk), robust=True)


@transaction.atomic
def encolar_invitacion(usuario):
    usuario = get_user_model().objects.select_for_update().filter(pk=usuario.pk).first()
    if not puede_confirmar_profesional(usuario):
        return False
    if CorreoAgenda.objects.filter(usuario=usuario, evento=Evento.INVITACION, destinatario=usuario.email,
                                  creado__gte=timezone.now() - timedelta(minutes=1)).exists():
        return False
    correo = CorreoAgenda.objects.create(usuario=usuario, destinatario=usuario.email, evento=Evento.INVITACION)
    transaction.on_commit(lambda: procesar_correo(correo.pk), robust=True)
    return True


def probar_correo(destinatario):
    correo = CorreoAgenda.objects.create(
        evento=Evento.PRUEBA, destinatario=destinatario, asunto='Correo de prueba | RG Beauty',
        mensaje='Este correo comprueba la conexión de RG Beauty con el servicio de envío.',
    )
    return procesar_correo(correo.pk)


def consumo_diario():
    zona = timezone.get_current_timezone()
    hoy = timezone.localdate()
    inicio = timezone.make_aware(datetime.combine(hoy, time.min), zona)
    fin = timezone.make_aware(datetime.combine(hoy + timedelta(days=1), time.min), zona)
    return CorreoAgenda.objects.filter(
        Q(enviado_en__gte=inicio, enviado_en__lt=fin) | Q(ultimo_intento__gte=inicio, ultimo_intento__lt=fin),
    ).aggregate(
        enviados=Count('pk', filter=Q(enviado_en__gte=inicio, enviado_en__lt=fin)),
        fallidos=Count('pk', filter=Q(ultimo_intento__gte=inicio, ultimo_intento__lt=fin, estado=Estado.FALLIDO)),
        por_revisar=Count('pk', filter=Q(ultimo_intento__gte=inicio, ultimo_intento__lt=fin, estado=Estado.INCIERTO)),
    )


def _contenido(correo, ahora):
    if correo.evento == Evento.PRUEBA:
        return correo.destinatario, correo.asunto, correo.mensaje, ''
    if correo.evento == Evento.INVITACION:
        usuario = correo.usuario
        if (not puede_confirmar_profesional(usuario) or correo.destinatario != usuario.email
                or ahora - correo.creado >= timedelta(hours=24)):
            return None
        ruta = reverse('confirmar_cuenta_profesional')
        enlace = f'{settings.CORREOS_URL_PUBLICA}{ruta}#{usuario.pk}:{token_invitacion.make_token(usuario)}'
        return (
            usuario.email, 'Confirma tu cuenta profesional | RG Beauty',
            f'Tu cuenta profesional en RG Beauty ya está creada. Confírmala para entrar a tu agenda.\n\n'
            f'{enlace}\n\n'
            'El enlace vence en una hora y se puede usar una sola vez.', enlace,
        )
    if correo.evento == Evento.RECUPERACION:
        usuario = correo.usuario
        if usuario is None or not puede_recuperar_clave(usuario) or ahora - correo.creado >= timedelta(minutes=30):
            return None
        ruta = reverse('recuperar_clave_confirmar', kwargs={
            'uidb64': urlsafe_base64_encode(force_bytes(usuario.pk)),
            'token': default_token_generator.make_token(usuario),
        })
        # La clave se genera al enviar y nunca se guarda en la cola.
        enlace = f'{settings.CORREOS_URL_PUBLICA}{ruta}'
        return (
            usuario.email, 'Recupera tu contraseña | RG Beauty',
            f'Solicitaste cambiar la contraseña de tu cuenta de RG Beauty.\n\n'
            f'{enlace}\n\n'
            'El enlace vence en una hora. Si no lo solicitaste, puedes ignorar este correo.',
            enlace,
        )
    if correo.evento == Evento.RECORDATORIO:
        reserva = correo.reserva
        if not reserva or not reserva.gestionable_por_cliente or correo.clave != _clave_recordatorio(reserva):
            return None
    return (correo.cliente.correo, correo.asunto, correo.mensaje, '') if correo.cliente else None


@transaction.atomic
def _tomar_correo(pk, ahora, configuracion):
    correo = CorreoAgenda.objects.select_for_update().filter(
        pk=pk, estado=Estado.PENDIENTE, proximo_intento__lte=ahora,
    ).first()
    if correo is None:
        return None
    automatico = correo.evento not in EVENTOS_DE_CUENTA
    permitido = not automatico or (configuracion.activa and correo.evento in configuracion.eventos)
    contenido = _contenido(correo, ahora) if permitido or correo.evento == Evento.RECORDATORIO else None
    if correo.evento == Evento.RECORDATORIO and contenido is not None:
        reserva = correo.reserva
        cita = timezone.make_aware(datetime.combine(reserva.fecha, reserva.hora), timezone.get_current_timezone())
        ventana = cita.astimezone(UTC) - configuracion.intervalo_recordatorio
        if not permitido or ventana > ahora:
            correo.proximo_intento = min(cita, max(ventana, ahora + timedelta(minutes=5)))
            correo.save(update_fields=['proximo_intento'])
            return None
    if contenido is None:
        correo.estado = Estado.DESCARTADO
        correo.detalle_error = 'Notificación desactivada.' if not permitido else 'El aviso ya no aplica.'
        correo.save(update_fields=['estado', 'detalle_error'])
        return None
    try:
        validate_email(contenido[0])
    except ValidationError:
        correo.estado = Estado.FALLIDO
        correo.ultimo_intento = ahora
        correo.detalle_error = 'Dirección de correo inválida.'
        correo.save(update_fields=['estado', 'detalle_error', 'ultimo_intento'])
        return None

    correo.estado = Estado.ENVIANDO
    correo.ultimo_intento = ahora
    correo.intentos += 1
    correo.save(update_fields=['estado', 'ultimo_intento', 'intentos'])
    return correo, contenido


def procesar_correo(pk):
    if not correo_disponible():
        return False
    ahora = timezone.now()
    tomado = _tomar_correo(pk, ahora, ConfiguracionCorreos.actual())
    if tomado is None:
        return False
    correo, (destinatario, asunto, mensaje, enlace_privado) = tomado
    try:
        if not _enviar(asunto, mensaje, destinatario, correo.pk, evento=correo.evento,
                       enlace_privado=enlace_privado):
            raise ErrorCorreo('El servicio de envío no aceptó el correo.', reintentable=True)
    except ErrorCorreo as error:
        fallo = error
    except ERRORES_CONEXION:
        fallo = ErrorCorreo('No se pudo preparar el envío.', reintentable=True)
    else:
        fallo = None

    cambios = {'estado': Estado.ENVIADO, 'enviado_en': timezone.now(), 'detalle_error': ''}
    if fallo:
        estado = Estado.INCIERTO if fallo.incierto else Estado.FALLIDO
        cambios = {'estado': estado, 'detalle_error': str(fallo)}
        if fallo.reintentable and correo.intentos < 5 and correo.evento != Evento.PRUEBA:
            cambios.update(estado=Estado.PENDIENTE,
                           proximo_intento=ahora + timedelta(minutes=5 * 2 ** (correo.intentos - 1)))
        logger.warning('Correo %s: %s', correo.pk, fallo)
    CorreoAgenda.objects.filter(pk=pk, estado=Estado.ENVIANDO, intentos=correo.intentos).update(**cambios)
    return fallo is None


def cancelar_reservas_vencidas():
    vencidas = Reserva.objects.filter(Reserva.confirmaciones_vencidas())
    for pk in vencidas.order_by('vence_confirmacion', 'pk').values_list('pk', flat=True)[:25]:
        with transaction.atomic():
            reserva = vencidas.select_for_update().filter(pk=pk).first()
            if reserva is None:
                continue
            reserva.estado = 'cancelado'
            reserva.save(update_fields=['estado'])
            registrar_accion_reserva(reserva, 'Se canceló automáticamente la reserva al vencer el plazo de confirmación.')
            encolar_cita(reserva, Evento.CANCELACION, inmediato=False)


def procesar_correos(limite=10):
    if not correo_disponible():
        return 0
    ahora = timezone.localtime()
    configuracion = ConfiguracionCorreos.actual()
    CorreoAgenda.objects.filter(
        estado=Estado.ENVIANDO, ultimo_intento__lt=ahora - timedelta(minutes=5),
    ).update(estado=Estado.INCIERTO, detalle_error='El intento se interrumpió antes de guardar el resultado.')
    if configuracion.activa and Evento.RECORDATORIO in configuracion.eventos:
        _programar_recordatorios(ahora, configuracion)

    pendientes = list(CorreoAgenda.objects.filter(
        estado=Estado.PENDIENTE, proximo_intento__lte=ahora,
    ).order_by('proximo_intento', 'creado', 'pk').values_list('pk', flat=True)[:limite])
    return sum(procesar_correo(pk) for pk in pendientes)


def _programar_recordatorios(ahora, configuracion):
    hasta = timezone.localtime(timezone.now() + configuracion.intervalo_recordatorio)
    registros = CorreoAgenda.objects.filter(
        reserva_id=OuterRef('pk'), evento__in=(Evento.RESERVA, Evento.REAGENDAMIENTO),
    )
    reservas = Reserva.objects.exclude(estado='cancelado').filter(
        Q(recordatorio_habilitado=True) | Exists(registros),
        Q(fecha__gt=ahora.date()) | Q(fecha=ahora.date(), hora__gt=ahora.time()),
        Q(fecha__lt=hasta.date()) | Q(fecha=hasta.date(), hora__lte=hasta.time()),
    ).select_related('id_cliente', 'id_personal', 'id_personal_servicio__id_servicio', 'id_abono')
    for reserva in reservas.iterator(chunk_size=100):
        encolar_cita(reserva, Evento.RECORDATORIO, clave=_clave_recordatorio(reserva),
                     inmediato=False, configuracion=configuracion)
