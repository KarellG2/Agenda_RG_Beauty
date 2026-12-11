from collections import defaultdict
from datetime import date, datetime, time, timedelta
from tempfile import TemporaryFile
from uuid import uuid4

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from .forms import *
from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import Group
from django.core.management import CommandError
from django.db.models import Case, Count, Exists, F, Max, Min, OuterRef, Q, Value, When
from django.db.models.functions import ExtractWeekDay
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.urls import reverse
from django.templatetags.static import static
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.dateparse import parse_datetime
from django.utils.http import url_has_allowed_host_and_scheme
from .models import *
from . import correos, mercado_pago, sms
from .invitaciones import puede_confirmar_profesional, token_invitacion
from .permisos import (
    GRUPOS_ACCESO, es_admin, es_duena, es_personal, es_profesional, grupo_acceso,
    puede_asignar_duena, puede_gestionar_citas,
)
from .respaldos import almacenamiento_respaldos, escribir_respaldo, puede_descargar_respaldo
from .seguridad_acceso import (
    confirmar_sesion_django, nombre_login_equipo, puede_administrar_django, puede_consultar_django,
)
from .utility import registrar_accion, registrar_accion_reserva, registrar_pago_reserva
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from django.core.paginator import Paginator
from functools import wraps
from django.contrib.auth.views import redirect_to_login

def es_cliente(user):
    return (
        user.is_authenticated and user.is_active
        and not es_personal(user)
        and Cliente.objects.filter(usuario=user).exists()
    )

# IA
def es_usuario_reservas(user):
    # Usuarios que pueden ver la colección general de reservas: administradores y clientes.
    return puede_gestionar_citas(user) or es_cliente(user)

def es_usuario_reserva(user):
    # Usuarios autorizados para entrar al detalle o edición de una reserva individual.
    return es_personal(user) or es_cliente(user)

def requiere_rol(test_func, login_url='login'):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(),login_url=login_url)
            if not test_func(request.user):
                return render(request, 'acceso_denegado.html', status=403)
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator

# Create your views here.
def home(request):
    if es_cliente(request.user):
        return redirect('landing_cliente')

    servicios = Servicio.objects.select_related('categoria').annotate(
        precio_minimo=Min('personal_asignado__precio'),
        precio_maximo=Max('personal_asignado__precio'),
        tiene_foto=Exists(FotoServicio.objects.filter(servicio_id=OuterRef('pk'))),
    ).order_by('nombre_s')
    return render(request, 'landing_publica.html', {'servicios': servicios})


@require_safe
def favicon(request):
    return redirect(static('assets/Icon.png'))


@require_safe
@cache_control(public=True, no_cache=True)
def servicio_foto(request, pk):
    foto = get_object_or_404(FotoServicio, pk=pk)
    return HttpResponse(bytes(foto.imagen), content_type='image/jpeg')


@never_cache
@user_passes_test(es_cliente, login_url='login_cliente')
def landing_cliente(request):
    cliente = get_object_or_404(Cliente, usuario=request.user)
    ahora = timezone.localtime()
    citas = Reserva.objects.filter(
        Q(fecha__gt=ahora.date()) | Q(fecha=ahora.date(), hora__gt=ahora.time()),
        id_cliente=cliente,
    ).exclude(estado='cancelado').exclude(Reserva.confirmaciones_vencidas()).select_related(
        'id_personal',
        'id_personal_servicio__id_servicio',
    ).order_by('fecha', 'hora')
        
    return render(
        request,
        'home_cliente.html',
        {'citas': citas, 'cliente': cliente, 'landing_cliente': True},
    )


def dashboard(request):
    return render(request, 'dashboard.html')

@never_cache
@user_passes_test(es_cliente, login_url='login_cliente')
def ver_citas_cliente(request):
    correos.cancelar_reservas_vencidas()
    cliente = _cliente_actual(request)
    if cliente is None:
        return redirect('login_cliente')

    citas = Reserva.objects.filter(
        id_cliente=cliente
    ).select_related(
        'id_personal',
        'id_abono',
        'id_personal_servicio__id_servicio',
        'id_personal_servicio__id_personal'
    ).order_by('fecha', 'hora')
    
    q = request.GET.get('q', '').strip()
    if q:
        citas = citas.filter(
            # filtro servicio o profesional
            Q(id_personal_servicio__id_servicio__nombre_s__icontains=q) |
            Q(id_personal__nombre__icontains=q)
        ).distinct()
        
    servicio_id = request.GET.get('servicio', '').strip()
    if servicio_id:
        if len(servicio_id) <= 10 and servicio_id.isascii() and servicio_id.isdecimal():
            citas = citas.filter(id_personal_servicio__id_servicio_id=int(servicio_id))
        else:
            servicio_id = ''
            citas = citas.none()
            messages.warning(request, 'Selecciona un servicio válido.')
    
    paginator = Paginator(citas, 5)  # 5 citas por página
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    porcentaje = ConfiguracionAbono.porcentaje_actual()
    for cita in page_obj:
        cita.porcentaje_configurado = porcentaje
    
    servicios = Servicio.objects.order_by('nombre_s')
    
    return render(request, 
                'ver_citas_cliente.html', {
                'citas': page_obj,
                'servicios': servicios,
                'servicio_id': servicio_id,
                'q': q,
                'pago_en_linea': mercado_pago.disponible(),
            })


def _cliente_actual(request):
    if es_cliente(request.user):
        return Cliente.objects.filter(usuario=request.user).first()
    return None


def _reserva_permitida(request, pk):
    reserva = get_object_or_404(
        Reserva.objects.select_related(
            'id_cliente',
            'id_abono',
            'id_personal',
            'id_personal_servicio__id_servicio',
            'id_personal_servicio__id_personal',
        ),
        pk=pk,
    )

    if puede_gestionar_citas(request.user):
        return reserva, None

    if es_profesional(request.user):
        personal = Personal.objects.filter(usuario=request.user).first()
        if personal is None or reserva.id_personal_id != personal.pk:
            return None, render(request, 'acceso_denegado.html', status=403)
        return reserva, None

    cliente = _cliente_actual(request)
    if cliente is None:
        return None, redirect('login_cliente')
    if reserva.id_cliente_id != cliente.pk:
        return None, render(request, 'acceso_denegado.html', status=403)
    return reserva, None

@never_cache
@requiere_rol(es_usuario_reserva, login_url='login_cliente')
def reserva_detalle(request, pk):
    reserva, respuesta = _reserva_permitida(request, pk)
    if respuesta:
        return respuesta
    return render(request, 'reserva_detalle.html', {
        'reserva': reserva,
        'vista_cliente': not es_personal(request.user),
        'pago_en_linea': mercado_pago.disponible(),
    })


def _pagar_saldo_cliente(request, reserva):
    if reserva.id_abono_id:
        reserva.id_abono = PagoAbono.objects.select_for_update().get(pk=reserva.id_abono_id)
    if not reserva.puede_pagar_saldo:
        messages.error(request, 'Esta cita ya no está disponible para ese pago.')
        return redirect('pagar_cita_cliente')

    abono = reserva.id_abono
    if abono.simulado:
        importe = reserva.saldo_restante
        abono.saldo_pagado += importe
        abono.save(update_fields=['saldo_pagado'])
        registrar_pago_reserva(reserva, importe, usuario=request.user, saldo=True)
        correos.encolar_pago(reserva, saldo=True, monto=importe)
        messages.success(request, 'El saldo de tu cita quedó pagado.')
        return redirect('ver_citas_cliente')

    if not mercado_pago.disponible():
        messages.error(request, 'El pago en línea del saldo no está disponible en este momento.')
        return redirect('ver_citas_cliente')
    try:
        return redirect(mercado_pago.checkout_saldo(reserva))
    except mercado_pago.MercadoPagoError:
        messages.error(request, 'No se pudo abrir Mercado Pago. Inténtalo de nuevo.')
        return redirect('reserva_confirmar_cliente', pk=reserva.pk)


@never_cache
@requiere_rol(es_cliente, login_url='login_cliente')
@require_http_methods(['GET', 'POST'])
def pagar_cita_cliente(request, pk=None):
    cliente = _cliente_actual(request)
    citas_propias = Reserva.objects.filter(id_cliente=cliente)
    pago_en_linea = mercado_pago.disponible()
    if request.method == 'POST':
        cita_id = request.POST.get('cita', '')
        modalidad = request.POST.get('modalidad')
        if (
            not 0 < len(cita_id) <= 10
            or not cita_id.isascii()
            or not cita_id.isdecimal()
            or modalidad not in (*Reserva.ModalidadPago.values, 'saldo')
        ):
            messages.error(request, 'Selecciona una cita y una opción de pago.')
            return redirect('pagar_cita_cliente')
        with transaction.atomic():
            reserva = get_object_or_404(citas_propias.select_for_update(), pk=cita_id)
            if not reserva.gestionable_por_cliente:
                messages.error(request, 'Esta cita ya no está disponible para pagar.')
                return redirect('pagar_cita_cliente')
            if modalidad == 'saldo':
                return _pagar_saldo_cliente(request, reserva)
            if reserva.id_abono_id:
                messages.error(request, 'Esta cita ya no está disponible para ese pago.')
                return redirect('pagar_cita_cliente')
            if reserva.enlace_mercado_pago and pago_en_linea:
                return redirect(reserva.enlace_mercado_pago)
            reserva.fijar_condiciones_pago()
            porcentaje_mostrado = request.POST.get('porcentaje_abono')
            if modalidad == Reserva.ModalidadPago.ABONO and porcentaje_mostrado is not None:
                if porcentaje_mostrado != str(reserva.porcentaje_abono_acordado):
                    messages.warning(request, 'El porcentaje de abono cambió. Revisa el nuevo monto antes de continuar.')
                    return redirect('reserva_confirmar_cliente', pk=reserva.pk)
            reserva.modalidad_pago = modalidad
            if pago_en_linea:
                reserva.referencia_mercado_pago = uuid4()
                try:
                    importe, enlace = mercado_pago.crear_checkout(reserva)
                except mercado_pago.MercadoPagoError:
                    messages.error(request, 'No se pudo abrir Mercado Pago. Inténtalo de nuevo.')
                    return redirect('reserva_confirmar_cliente', pk=reserva.pk)
                reserva.importe_mercado_pago = importe
                reserva.enlace_mercado_pago = enlace
                reserva.save(update_fields=[
                    'precio_acordado', 'porcentaje_abono_acordado', 'modalidad_pago', 'referencia_mercado_pago',
                    'importe_mercado_pago', 'enlace_mercado_pago',
                ])
                return redirect(enlace)
            if reserva.enlace_mercado_pago:
                messages.error(request, 'Esta cita ya tiene un pago en línea iniciado.')
                return redirect('pagar_cita_cliente')
            reserva.id_abono = PagoAbono.objects.create(
                valor=reserva.importe_pago_solicitado,
                fecha=timezone.localdate(),
                simulado=True,
            )
            reserva.estado = 'confirmado'
            reserva.save(update_fields=[
                'precio_acordado', 'porcentaje_abono_acordado', 'modalidad_pago', 'id_abono', 'estado',
            ])
            registrar_pago_reserva(reserva, reserva.id_abono.valor, usuario=request.user)
            correos.encolar_pago(reserva)
        messages.success(request, 'Tu cita ha sido confirmada.')
        return redirect('ver_citas_cliente')

    ahora = timezone.localtime()
    abonos_con_pago_de_saldo = Q(id_abono__simulado=True)
    if pago_en_linea:
        abonos_con_pago_de_saldo |= Q(id_abono__pago_mercado_pago__isnull=False) & ~Q(id_abono__pago_mercado_pago='')
    citas = citas_propias.filter(
        Q(id_abono__isnull=True)
        | Q(
            abonos_con_pago_de_saldo,
            modalidad_pago=Reserva.ModalidadPago.ABONO,
            precio_acordado__gt=F('id_abono__valor') + F('id_abono__saldo_pagado'),
        ),
    ).exclude(estado='cancelado').exclude(Reserva.confirmaciones_vencidas()).filter(
        Q(fecha__gt=ahora.date()) | Q(fecha=ahora.date(), hora__gt=ahora.time()),
    ).select_related('id_abono__checkout_saldo', 'id_personal_servicio__id_servicio').order_by('fecha', 'hora', 'pk')
    seleccion = str(pk) if pk is not None else request.GET.get('cita', '')
    reserva = None
    if seleccion:
        if len(seleccion) > 10 or not seleccion.isascii() or not seleccion.isdecimal():
            return redirect('pagar_cita_cliente')
        reserva = get_object_or_404(citas, pk=seleccion)
        reserva.porcentaje_configurado = ConfiguracionAbono.porcentaje_actual()
    pagando_saldo = bool(reserva and reserva.id_abono_id)
    return render(request, 'pagar_cita_cliente.html', {
        'citas': citas,
        'reserva': reserva,
        'pago_en_linea': pago_en_linea and (not pagando_saldo or not reserva.id_abono.simulado),
        'pagando_saldo': pagando_saldo,
        'saldo_iniciado': pagando_saldo and hasattr(reserva.id_abono, 'checkout_saldo'),
        'enlace_pago_inicial': reserva.enlace_mercado_pago if reserva and not pagando_saldo else '',
    })


@csrf_exempt
@require_POST
def mercado_pago_webhook(request):
    if not mercado_pago.disponible():
        return HttpResponse(status=503)
    pago_id = request.GET.get('data.id', '')
    if not 0 < len(pago_id) <= 32 or not pago_id.isascii() or not pago_id.isdecimal():
        return HttpResponse(status=400)
    if not mercado_pago.firma_valida(request, pago_id):
        return HttpResponse(status=403)
    try:
        mercado_pago.verificar_pago(pago_id)
    except mercado_pago.MercadoPagoError:
        return HttpResponse(status=503)
    return HttpResponse(status=200)


def _validar_horario_al_guardar(form, servicio, fecha, hora, reserva=None, comprobar_bloqueo=True):
    if comprobar_bloqueo:
        DiaAgenda.bloquear(fecha)
        bloqueos = BloqueoAgenda.objects.filter(dia_id=fecha).filter(
            Q(personal__isnull=True) | Q(personal_id=servicio.id_personal_id),
        ).values_list('desde', 'hasta')
        if intervalo_bloqueado(hora, timedelta(minutes=servicio.duracion_aproximada), bloqueos):
            form.add_error('hora', 'La agenda está bloqueada para ese horario. Selecciona otro.')
            return False

    Personal.objects.select_for_update().get(pk=servicio.id_personal_id)
    if reserva_se_superpone(servicio, fecha, hora, excluir_reserva=reserva):
        form.add_error('hora', 'Ese profesional ya tiene una cita en ese horario.')
        return False
    return True


def _reagendar_reserva_cliente(request, reserva):
    if request.method == 'GET' and 'horarios' in request.GET:
        if not reserva.gestionable_por_cliente:
            return JsonResponse({'horarios': []}, status=409)
        try:
            fecha = date.fromisoformat(request.GET['horarios'])
        except ValueError:
            return JsonResponse({'horarios': []}, status=400)
        return JsonResponse({'horarios': horarios_para_servicio(
            reserva.id_personal_servicio, fecha, reserva,
            exigir_plazo_confirmacion=bool(reserva.vence_confirmacion and not reserva.id_abono_id),
        )})
    if not reserva.gestionable_por_cliente:
        messages.error(request, 'Esta cita ya no se puede reagendar.')
        return redirect('ver_citas_cliente')
    if request.method == 'POST':
        with transaction.atomic():
            reserva = get_object_or_404(Reserva.objects.select_for_update(), pk=reserva.pk)
            if not reserva.gestionable_por_cliente:
                messages.error(request, 'Esta cita ya no se puede reagendar.')
                return redirect('ver_citas_cliente')
            horario_anterior = (reserva.fecha, reserva.hora)
            form = ReagendarReservaForm(request.POST, instance=reserva)
            if form.is_valid() and _validar_horario_al_guardar(
                form, reserva.id_personal_servicio, reserva.fecha, reserva.hora, reserva,
            ):
                if reserva.vence_confirmacion and not reserva.id_abono_id:
                    limite = Reserva.limite_para_confirmar(reserva.fecha, reserva.hora, timezone.now())
                    reserva.vence_confirmacion = min(reserva.vence_confirmacion, limite)
                reserva.save(update_fields=['fecha', 'hora', 'vence_confirmacion'])
                if (reserva.fecha, reserva.hora) != horario_anterior:
                    _registrar_reagendamiento(request.user, reserva, *horario_anterior)
                    correos.encolar_cita(reserva, correos.Evento.REAGENDAMIENTO)
                messages.success(request, 'Tu cita ha sido reagendada.')
                return redirect('ver_citas_cliente')
    elif request.method == 'GET':
        form = ReagendarReservaForm(instance=reserva)
    else:
        return HttpResponseNotAllowed(['GET', 'POST'])
    return render(request, 'reserva_admin_form.html', {
        'reserva': reserva,
        'form': form,
        'reagendar': True,
    })


def _registrar_reagendamiento(usuario, reserva, fecha_anterior, hora_anterior):
    accion = 'Se actualizó el horario de la reserva' if reserva.estado == 'cancelado' else 'Se reagendó la reserva'
    registrar_accion_reserva(
        reserva,
        f'{accion} del {fecha_anterior:%d/%m/%Y} a las {hora_anterior:%H:%M} '
        f'al {reserva.fecha:%d/%m/%Y} a las {reserva.hora:%H:%M}.',
        usuario=usuario,
    )


@never_cache
@requiere_rol(es_usuario_reserva, login_url='login_cliente')
def reserva_editar(request, pk):
    reserva, respuesta = _reserva_permitida(request, pk)
    if respuesta:
        return respuesta

    if not es_personal(request.user):
        return _reagendar_reserva_cliente(request, reserva)

    acceso_completo = es_admin(request.user)
    gestion = puede_gestionar_citas(request.user)
    form_class = ReservaAdminForm if acceso_completo else ReservaAsistenteForm if gestion else ReservaForm
    personal_autorizado = None if gestion else reserva.id_personal_id
    if request.method == 'GET' and 'horarios' in request.GET:
        servicio_id = request.GET.get('servicio', '')
        try:
            fecha = date.fromisoformat(request.GET['horarios'])
        except ValueError:
            return JsonResponse({'horarios': []}, status=400)
        if not (0 < len(servicio_id) <= 10 and servicio_id.isascii() and servicio_id.isdecimal()):
            return JsonResponse({'horarios': []}, status=400)
        asignaciones = ServicioPersonal.objects.all()
        if personal_autorizado is not None:
            asignaciones = asignaciones.filter(id_personal_id=personal_autorizado)
        servicio = get_object_or_404(asignaciones, pk=servicio_id)
        disponibles = dict(horarios_para_servicio(servicio, fecha, reserva, incluir_horas_pasadas=True))
        if fecha == reserva.fecha and servicio.pk == reserva.id_personal_servicio_id:
            hora_actual = reserva.hora.strftime('%H:%M')
            disponibles.setdefault(hora_actual, f'{hora_actual} · Horario actual')
        return JsonResponse({'horarios': sorted(disponibles.items())})

    if request.method == 'POST':
        with transaction.atomic():
            reserva = get_object_or_404(Reserva.objects.select_for_update(), pk=pk)
            if not gestion and reserva.id_personal_id != personal_autorizado:
                return render(request, 'acceso_denegado.html', status=403)
            horario_anterior = (reserva.fecha, reserva.hora, reserva.id_personal_servicio_id)
            asignacion_anterior = reserva.id_personal_servicio
            estado_anterior = reserva.estado
            activar_reserva = estado_anterior == 'cancelado'
            form = form_class(
                request.POST, instance=reserva, cliente=reserva.id_cliente,
                personal_id=personal_autorizado,
            )
            if form.is_valid():
                reserva = form.save(commit=False)
                reserva.id_personal = reserva.id_personal_servicio.id_personal
                horario_nuevo = (reserva.fecha, reserva.hora, reserva.id_personal_servicio_id)
                if reserva.estado != 'cancelado' and not _validar_horario_al_guardar(
                    form, reserva.id_personal_servicio, reserva.fecha, reserva.hora, reserva,
                    comprobar_bloqueo=activar_reserva or horario_nuevo != horario_anterior,
                ):
                    return render(request, 'reserva_admin_form.html', {
                        'form': form, 'reserva': reserva, 'es_admin': gestion,
                    })
                nuevo_abono = acceso_completo and reserva.estado == 'confirmado' and not reserva.id_abono_id
                if nuevo_abono:
                    reserva.fijar_condiciones_pago()
                    reserva.id_abono = PagoAbono.objects.create(
                        valor=reserva.importe_pago_solicitado,
                        fecha=timezone.localdate(),
                    )
                if acceso_completo and reserva.id_abono_id and reserva.estado != 'cancelado':
                    reserva.estado = 'confirmado'
                if activar_reserva:
                    reserva.vence_confirmacion = None
                reserva.save()
                form.save_m2m()
                if reserva.estado == 'cancelado' and estado_anterior != 'cancelado':
                    registrar_accion_reserva(reserva, 'Se canceló la reserva.', usuario=request.user)
                    correos.encolar_cita(reserva, correos.Evento.CANCELACION)
                elif reserva.estado != 'cancelado' and (horario_nuevo != horario_anterior or activar_reserva):
                    if activar_reserva:
                        registrar_accion_reserva(reserva, 'Se reactivó la reserva.', usuario=request.user)
                    correos.encolar_cita(reserva, correos.Evento.REAGENDAMIENTO)
                if (reserva.fecha, reserva.hora) != horario_anterior[:2]:
                    _registrar_reagendamiento(request.user, reserva, *horario_anterior[:2])
                if reserva.id_personal_servicio_id != asignacion_anterior.pk:
                    asignacion = reserva.id_personal_servicio
                    registrar_accion_reserva(
                        reserva,
                        f'Se actualizó la reserva de {asignacion_anterior.id_servicio.nombre_s} '
                        f'({asignacion_anterior.id_personal.nombre}) a {asignacion.id_servicio.nombre_s} '
                        f'({asignacion.id_personal.nombre}).',
                        usuario=request.user,
                    )
                if reserva.estado != estado_anterior and 'cancelado' not in (reserva.estado, estado_anterior):
                    registrar_accion_reserva(
                        reserva, f'Se actualizó el estado a {reserva.get_estado_display().lower()}.', usuario=request.user,
                    )
                if nuevo_abono:
                    registrar_pago_reserva(reserva, reserva.id_abono.valor, usuario=request.user)
                    correos.encolar_pago(reserva)
                messages.success(request, 'La reserva se actualizó correctamente.')
                return redirect('reserva_detalle', pk=reserva.pk)
    elif request.method == 'GET':
        form = form_class(instance=reserva, cliente=reserva.id_cliente, personal_id=personal_autorizado)
    else:
        return HttpResponseNotAllowed(['GET', 'POST'])

    return render(request, 'reserva_admin_form.html', {
        'form': form,
        'reserva': reserva,
        'es_admin': gestion,
    })

@never_cache
@requiere_rol(es_usuario_reserva, login_url='login_cliente')
def reserva_eliminar(request, pk):
    acceso_completo = es_admin(request.user)
    if es_personal(request.user) and not acceso_completo:
        return render(request, 'acceso_denegado.html', status=403)

    reserva, respuesta = _reserva_permitida(request, pk)
    if respuesta:
        return respuesta
    if not acceso_completo:
        if request.method == 'GET':
            if not reserva.gestionable_por_cliente:
                messages.error(request, 'Esta cita ya no se puede cancelar.')
                return redirect('ver_citas_cliente')
            return render(request, 'reserva_accion_cliente.html', {'reserva': reserva})
        if request.method != 'POST':
            return HttpResponseNotAllowed(['GET', 'POST'])
        with transaction.atomic():
            reserva = get_object_or_404(Reserva.objects.select_for_update(), pk=pk)
            if reserva.gestionable_por_cliente:
                reserva.estado = 'cancelado'
                reserva.save(update_fields=['estado'])
                registrar_accion_reserva(reserva, 'Se canceló la reserva.', usuario=request.user)
                correos.encolar_cita(reserva, correos.Evento.CANCELACION)
                aviso = 'Tu cita ha sido cancelada.'
                if reserva.id_abono_id and not reserva.id_abono.simulado:
                    aviso += ' El equipo gestionará el reembolso de tu pago en 2 a 3 días.'
                messages.success(request, aviso)
            elif reserva.estado != 'cancelado':
                messages.error(request, 'Esta cita ya no se puede cancelar.')
        return redirect('ver_citas_cliente')
    if request.method == 'GET':
        return render(request, 'reserva_confirmar_eliminar.html', {
            'reserva': reserva,
        })
    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])

    with transaction.atomic():
        reserva = get_object_or_404(Reserva.objects.select_for_update(), pk=pk)
        if reserva.estado != 'cancelado' and reserva.gestionable_por_cliente:
            correos.encolar_cita(reserva, correos.Evento.CANCELACION)
        registrar_accion_reserva(reserva, 'Se eliminó la reserva.', usuario=request.user)
        reserva.delete()
    messages.success(request, 'La reserva se eliminó correctamente.')
    return redirect('agendar_cita_admin')

@never_cache
@require_http_methods(['GET', 'POST'])
def agendar_cita(request):
    if request.method == 'GET' and 'horarios' in request.GET:
        servicio_id = request.GET.get('servicio', '')
        try:
            fecha = date.fromisoformat(request.GET['horarios'])
        except ValueError:
            return JsonResponse({'horarios': []}, status=400)
        if not (0 < len(servicio_id) <= 10 and servicio_id.isascii() and servicio_id.isdecimal()):
            return JsonResponse({'horarios': []}, status=400)
        servicio = get_object_or_404(ServicioPersonal, pk=servicio_id)
        return JsonResponse({'horarios': horarios_para_servicio(
            servicio, fecha, exigir_plazo_confirmacion=not puede_gestionar_citas(request.user),
        )})

    cliente = _cliente_actual(request)
    gestion = puede_gestionar_citas(request.user)

    if request.method == 'POST':
        if request.user.is_authenticated and cliente is None and not gestion:
            return render(request, 'acceso_denegado.html', status=403)
        form = ReservaClienteForm(request.POST, cliente=cliente, permitir_cliente_existente=gestion)
        if form.is_valid():
            if request.user.is_authenticated:
                return _guardar_cita_cliente(request, form, cliente or form.cliente_existente)
            with transaction.atomic():
                disponible = _validar_formulario_cita_cliente(form)
            if disponible:
                datos = {campo: form[campo].value() for campo in form.fields}
                try:
                    _iniciar_codigo_cliente(request, 'reserva', form.cleaned_data['telefono_cliente'], datos)
                except sms.ErrorSMS as error:
                    form.add_error(None, str(error))
                else:
                    return redirect('verificar_codigo')
    else:
        form = ReservaClienteForm(cliente=cliente)
    return render(request, 'agendar_cita_cliente.html', {'form': form})


def _validar_formulario_cita_cliente(form):
    datos = form.cleaned_data
    return _validar_horario_al_guardar(
        form, datos['id_personal_servicio'], datos['fecha'], time.fromisoformat(datos['hora']),
    )


def _iniciar_sesion_cliente(request, usuario, *, recordar_sesion=False):
    login(request, usuario, backend='django.contrib.auth.backends.ModelBackend')
    request.session.set_expiry(settings.SESSION_COOKIE_AGE if recordar_sesion else 0)


def _guardar_cita_cliente(request, form, cliente=None, *, recordar_sesion=False):
    gestion = puede_gestionar_citas(request.user)
    with transaction.atomic():
        if not _validar_formulario_cita_cliente(form):
            return render(request, 'agendar_cita_cliente.html', {'form': form})
        vence_confirmacion = None
        if not gestion:
            ahora = timezone.now()
            vence_confirmacion = Reserva.limite_para_confirmar(
                form.cleaned_data['fecha'], time.fromisoformat(form.cleaned_data['hora']), ahora,
            )
            if vence_confirmacion <= ahora:
                form.add_error('hora', 'Elige una hora con más de 30 minutos de anticipación.')
                return render(request, 'agendar_cita_cliente.html', {'form': form})
        if cliente is None:
            try:
                with transaction.atomic():
                    cliente = Cliente.objects.create(
                        nombre_c=form.cleaned_data['nombre_cliente'].strip(),
                        telefono=form.cleaned_data['telefono_cliente'],
                        correo=form.cleaned_data['correo_cliente'].strip().lower(),
                    )
            except IntegrityError:
                if not form.marcar_contacto_registrado():
                    raise
                return render(request, 'agendar_cita_cliente.html', {'form': form})
            cliente.usuario = get_user_model().objects.create_user(
                username=f'cliente_{uuid4().hex}', email=cliente.correo,
            )
            cliente.save(update_fields=['usuario'])
        else:
            clientes = Cliente.objects.select_for_update().filter(pk=cliente.pk)
            if gestion:
                clientes = clientes.filter(
                    telefono_identidad=cliente.telefono_identidad, correo_identidad=cliente.correo_identidad,
                )
            else:
                clientes = clientes.filter(usuario_id=request.user.pk)
            cliente = clientes.first()
            if cliente is None:
                if gestion:
                    form.add_error(None, 'El contacto del cliente cambió. Revisa el teléfono y correo antes de guardar.')
                    return render(request, 'agendar_cita_cliente.html', {'form': form})
                return redirect('login_cliente')
        reserva = form.save(commit=False)
        reserva.id_cliente = cliente
        reserva.id_personal = reserva.id_personal_servicio.id_personal
        reserva.vence_confirmacion = vence_confirmacion
        reserva.save()
        form.save_m2m()
        usuario = request.user if gestion else cliente.usuario
        registrar_accion_reserva(
            reserva,
            f'Se creó la reserva de {reserva.id_personal_servicio.id_servicio.nombre_s} '
            f'para el {reserva.fecha:%d/%m/%Y} a las {reserva.hora:%H:%M}.',
            usuario=usuario,
        )
        correos.encolar_cita(reserva, correos.Evento.RESERVA)

    if gestion:
        messages.success(request, 'La cita se guardó correctamente.')
        return redirect('agendar_cita_admin')
    if not request.user.is_authenticated:
        _iniciar_sesion_cliente(request, cliente.usuario, recordar_sesion=recordar_sesion)
    messages.success(request, f'La cita se guardó correctamente. {reserva.aviso_confirmacion}')
    return redirect('ver_citas_cliente')

#VISTA ADMINISTRACION

@never_cache
@user_passes_test(es_personal, login_url='login')
def ver_citas(request):
    return render(request, 'ver_citas_cliente.html')


_PAGO_COMPLETO = Q(id_abono__isnull=False) & (
    Q(modalidad_pago=Reserva.ModalidadPago.TOTAL)
    | Q(precio_acordado__lte=F('id_abono__valor') + F('id_abono__saldo_pagado'))
    | Q(precio_acordado__isnull=True, id_abono__valor__lte=0)
)
PAGOS_RESERVA = {
    'sin_pago': ('Sin pago', Q(id_abono__isnull=True)),
    'abono': ('Con abono', Q(id_abono__isnull=False) & ~_PAGO_COMPLETO),
    'pagado': ('Pago completo', _PAGO_COMPLETO),
}


@never_cache
@requiere_rol(es_personal)
@require_http_methods(['GET', 'POST'])
def vista_administracion(request):
    if request.method == 'POST':
        if not es_admin(request.user):
            return render(request, 'acceso_denegado.html', status=403)
        return _actualizar_abono(request, 'vista_administracion')

    correos.cancelar_reservas_vencidas()
    hoy = timezone.localdate()
    reservas = Reserva.objects.all()
    personal_actual = None
    if es_profesional(request.user):
        personal_actual = get_object_or_404(Personal, usuario=request.user)
        reservas = reservas.filter(id_personal=personal_actual)

    resumen = reservas.aggregate(
        citas_hoy=Count('pk', filter=Q(fecha=hoy)),
        pendientes=Count('pk', filter=Q(estado='pendiente')),
        confirmadas=Count('pk', filter=Q(estado='confirmado')),
        canceladas=Count('pk', filter=Q(estado='cancelado')),
        total_reservas=Count('pk'),
        **{
            clave: Count('pk', filter=regla & ~Q(estado='cancelado'))
            for clave, (_, regla) in PAGOS_RESERVA.items()
        },
    )
    total_reservas = resumen['total_reservas']
    canceladas = resumen['canceladas']
    resumen_pagos = [
        {'clave': clave, 'etiqueta': etiqueta, 'cantidad': resumen[clave]}
        for clave, (etiqueta, _) in PAGOS_RESERVA.items()
    ]
    estados_grafico = [
        {'clave': clave, 'etiqueta': etiqueta, 'cantidad': resumen[clave],
         'porcentaje': resumen[clave] * 100 / (total_reservas or 1)}
        for clave, etiqueta in (
            ('pendientes', 'Pendientes'), ('confirmadas', 'Confirmadas'), ('canceladas', 'Canceladas'),
        )
    ]
    paso = max(1, (total_reservas + 4) // 5)
    escala = paso * 5
    comparativa = [
        {'clave': clave, 'etiqueta': etiqueta, 'cantidad': resumen[clave],
         'altura': resumen[clave] * 1000 // escala}
        for clave, etiqueta in (
            ('citas_hoy', 'Citas de hoy'), ('pendientes', 'Pendientes'),
            ('confirmadas', 'Confirmadas'), ('canceladas', 'Canceladas'),
            ('total_reservas', 'Reservas totales'),
        )
    ]
    tasa_cancelacion = (
        round(canceladas * 100 / total_reservas, 1)
        if total_reservas else 0
    )

    horas = {}
    for fila in reservas.order_by().values('hora').annotate(
        total=Count('pk'),
        cancelaciones=Count('pk', filter=Q(estado='cancelado')),
    ):
        if fila['hora'] is None:
            continue
        bloque = fila['hora'].strftime('%H:00')
        datos = horas.setdefault(bloque, [0, 0])
        datos[0] += fila['total']
        datos[1] += fila['cancelaciones']

    nombres_dias = (
        'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo',
    )
    dias = {nombre: [0, 0] for nombre in nombres_dias}
    for fila in reservas.order_by().annotate(
        dia=ExtractWeekDay('fecha'),
    ).values('dia').annotate(
        total=Count('pk'),
        cancelaciones=Count('pk', filter=Q(estado='cancelado')),
    ):
        if fila['dia'] is not None:
            dias[nombres_dias[(fila['dia'] + 5) % 7]] = [
                fila['total'],
                fila['cancelaciones'],
            ]
    horas = dict(sorted(horas.items()))

    def serie(datos, indice):
        maximo_valor = max(
            (valores[indice] for valores in datos.values()),
            default=0,
        )
        return {
            'filas': [
                {
                    'etiqueta': etiqueta,
                    'cantidad': valores[indice],
                }
                for etiqueta, valores in datos.items()
            ],
            'hay_datos': bool(maximo_valor),
            'maximo': maximo_valor,
        }

    graficos_demanda = [
        {
            'titulo': 'Reservas por horario',
            **serie(horas, 0),
            'cancelacion': False,
        },
        {
            'titulo': 'Cancelaciones por horario',
            **serie(horas, 1),
            'cancelacion': True,
        },
        {
            'titulo': 'Reservas por día de la semana',
            **serie(dias, 0),
            'cancelacion': False,
        },
        {
            'titulo': 'Cancelaciones por día de la semana',
            **serie(dias, 1),
            'cancelacion': True,
        },
    ]

    notificaciones_pendientes = None
    if es_admin(request.user):
        pendientes = CorreoAgenda.objects.all()
        lectura = LecturaNotificaciones.objects.filter(usuario=request.user).first()
        if lectura:
            pendientes = pendientes.filter(creado__gt=lectura.leidas_hasta)
        notificaciones_pendientes = pendientes.count()
    return render(request, 'vista_administracion.html', {
        **resumen,
        'resumen_pagos': resumen_pagos,
        'estados_grafico': estados_grafico,
        'fin_pendientes': resumen['pendientes'] * 360 // (total_reservas or 1),
        'fin_confirmadas': (resumen['pendientes'] + resumen['confirmadas']) * 360 // (total_reservas or 1),
        'comparativa': comparativa,
        'marcas_comparativa': range(escala, -1, -paso),
        'clientes_registrados': (
            reservas.values('id_cliente').distinct().count()
            if personal_actual
            else Cliente.objects.count()
        ),
        'profesionales_registrados': (
            1 if personal_actual
            else Personal.objects.count()
        ),
        'servicios_registrados': (
            Servicio.objects.filter(
                personal_asignado__id_personal=personal_actual
            ).distinct().count()
            if personal_actual
            else Servicio.objects.count()
        ),
        'tasa_cancelacion': tasa_cancelacion,
        'graficos_demanda': graficos_demanda,
        'notificaciones_pendientes': notificaciones_pendientes,
    })


def _mostrar_configuracion(request, form_bloqueo=None, form_abono=None,
                           form_correos=None, form_correo_prueba=None):
    bloqueos = BloqueoAgenda.objects.filter(dia_id__gte=timezone.localdate()).select_related('personal').order_by(
        'dia_id', 'desde', 'pk',
    )
    acceso_respaldo = puede_descargar_respaldo(request.user)
    return render(request, 'configuracion_admin.html', {
        'form_bloqueo': form_bloqueo if form_bloqueo is not None else BloqueoAgendaForm(),
        'permite_rango_bloqueo': es_duena(request.user),
        'form_abono': form_abono if form_abono is not None else ConfiguracionAbonoForm(
            initial={'porcentaje': ConfiguracionAbono.porcentaje_actual()},
        ),
        'bloqueos': Paginator(bloqueos, 10).get_page(request.GET.get('page')),
        'puede_descargar_respaldo': acceso_respaldo,
        'puede_consultar_django': puede_consultar_django(request.user),
        'puede_administrar_django': puede_administrar_django(request.user),
        'form_correos': form_correos if form_correos is not None else ConfiguracionCorreosForm(
            instance=ConfiguracionCorreos.actual(),
        ),
        'form_correo_prueba': form_correo_prueba if form_correo_prueba is not None else CorreoPruebaForm(
            initial={'destinatario': request.user.email},
        ),
        'correo_disponible': correos.correo_disponible(),
        'consumo_correos': correos.consumo_diario(),
    })


def _actualizar_abono(request, destino):
    form = ConfiguracionAbonoForm(request.POST)
    if not form.is_valid():
        return _mostrar_configuracion(request, form_abono=form)

    porcentaje = form.cleaned_data['porcentaje']
    with transaction.atomic():
        configuracion, _ = ConfiguracionAbono.objects.select_for_update().get_or_create(pk=1)
        anterior = configuracion.porcentaje
        if anterior != porcentaje:
            configuracion.porcentaje = porcentaje
            configuracion.save(update_fields=['porcentaje'])
            registrar_accion(request.user, f'Se cambió el abono del {anterior} % al {porcentaje} %.')
    messages.success(request, 'Porcentaje de abono guardado.')
    return redirect(destino)


@never_cache
@requiere_rol(es_admin)
@require_http_methods(['GET', 'POST'])
def configuracion_admin(request):
    if request.method == 'GET':
        return _mostrar_configuracion(request)
    accion = request.POST.get('accion')
    if accion == 'abono':
        return _actualizar_abono(request, 'configuracion_admin')
    if accion == 'correos':
        return _actualizar_correos(request)
    if accion == 'probar_correo':
        return _probar_correo(request)
    if request.POST.get('fecha_fin') and not es_duena(request.user):
        return render(request, 'acceso_denegado.html', status=403)

    form = BloqueoAgendaForm(request.POST)
    if form.is_valid() and _guardar_bloqueos(request, form):
        return redirect('configuracion_admin')
    return _mostrar_configuracion(request, form_bloqueo=form)


@never_cache
@requiere_rol(puede_consultar_django)
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('password')
def confirmar_admin_django(request):
    panel_tecnico = request.GET.get('panel') == 'administracion'
    if panel_tecnico and not puede_administrar_django(request.user):
        return render(request, 'acceso_denegado.html', status=403)

    form = ConfirmarAdminDjangoForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        usuario = authenticate(request, username=request.user.get_username(), password=form.cleaned_data['password'])
        if usuario is not None and usuario.pk == request.user.pk:
            confirmar_sesion_django(request)
            registrar_accion(request.user, 'Se confirmó el acceso al panel de Django.')
            return redirect('admin:index' if panel_tecnico else 'consulta_django:index')
        form.add_error('password', 'No se pudo confirmar tu contraseña.')

    return render(request, 'confirmar_admin_django.html', {'form': form})


def _actualizar_correos(request):
    form = ConfiguracionCorreosForm(request.POST, instance=ConfiguracionCorreos.actual())
    if not form.is_valid():
        return _mostrar_configuracion(request, form_correos=form)
    with transaction.atomic():
        _, creado = ConfiguracionCorreos.objects.update_or_create(pk=1, defaults=form.cleaned_data)
        if creado or form.changed_data:
            registrar_accion(request.user, 'Se guardó la configuración de correos de citas.')
    messages.success(request, 'Configuración de correos guardada.')
    return redirect('configuracion_admin')


def _probar_correo(request):
    form = CorreoPruebaForm(request.POST)
    valido = form.is_valid()
    if not correos.correo_disponible():
        form.add_error(None, 'Primero conecta el servicio de correo.')
        valido = False
    if not valido:
        return _mostrar_configuracion(request, form_correo_prueba=form)
    if correos.probar_correo(form.cleaned_data['destinatario']):
        messages.success(request, 'El servicio de correo aceptó el envío de prueba.')
    else:
        messages.error(request, 'No se pudo confirmar el correo de prueba. Revisa el historial.')
    return redirect('configuracion_admin')


@never_cache
@requiere_rol(puede_descargar_respaldo)
@require_POST
def programar_respaldo(request):
    form = ProgramacionRespaldoForm(request.POST)
    if not form.is_valid():
        for errores in form.errors.values():
            for error in errores:
                messages.error(request, error)
        return redirect('configuracion_admin')

    activa = form.cleaned_data['activa']
    cada_horas = form.cleaned_data['cada_horas']
    if activa and not settings.RESPALDOS_ALMACENAMIENTO:
        messages.error(request, 'Primero conecta el almacenamiento privado de respaldos.')
        return redirect('configuracion_admin')

    with transaction.atomic():
        programa, _ = ProgramacionRespaldo.objects.select_for_update().get_or_create(pk=1)
        if (programa.activa, programa.cada_horas) != (activa, cada_horas):
            programa.activa = activa
            programa.cada_horas = cada_horas
            programa.proximo = timezone.now() if activa else None
            programa.reintentar_desde = None
            programa.fallo_reciente = False
            programa.save(update_fields=['activa', 'cada_horas', 'proximo', 'reintentar_desde', 'fallo_reciente'])
            if activa:
                registrar_accion(request.user, f'Se programaron respaldos automáticos cada {cada_horas} horas.')
            else:
                registrar_accion(request.user, 'Se pausaron los respaldos automáticos.')
    messages.success(request, 'Programación de respaldos guardada.')
    return redirect('configuracion_admin')


@never_cache
@requiere_rol(puede_descargar_respaldo)
@require_http_methods(['GET'])
def descargar_respaldo_programado(request, pk):
    respaldo = get_object_or_404(RespaldoProgramado, pk=pk)
    if not settings.RESPALDOS_ALMACENAMIENTO:
        return HttpResponse('El almacenamiento de respaldos no está disponible.', status=503)
    archivo = None
    try:
        archivo = almacenamiento_respaldos().open(respaldo.archivo, 'rb')
        return FileResponse(archivo, as_attachment=True, filename=respaldo.archivo, content_type='application/gzip')
    except FileNotFoundError:
        if archivo is not None:
            archivo.close()
        raise Http404('Esta copia ya no está disponible.') from None
    except Exception:
        if archivo is not None:
            archivo.close()
        return HttpResponse('No se pudo abrir el respaldo. Inténtalo nuevamente.', status=503)


@never_cache
@requiere_rol(es_admin)
@require_POST
def quitar_bloqueo_agenda(request, pk):
    bloqueo = get_object_or_404(BloqueoAgenda, pk=pk)
    return _quitar_bloqueo(request, bloqueo, 'configuracion_admin')


def _quitar_bloqueo(request, bloqueo, destino):
    with transaction.atomic():
        DiaAgenda.bloquear(bloqueo.dia_id, exclusivo=True)
        eliminados, _ = BloqueoAgenda.objects.filter(pk=bloqueo.pk, personal_id=bloqueo.personal_id).delete()
        if eliminados:
            registrar_accion(request.user, f'Se quitó el bloqueo de agenda para {bloqueo}.')
    messages.success(request, 'Bloqueo quitado.')
    return redirect(destino)


def _guardar_bloqueos(request, form, personal=None):
    datos = form.cleaned_data
    fecha, fin = datos['fecha'], datos['fecha_fin']
    desde, hasta = datos['desde'], datos['hasta']
    if personal and fecha == timezone.localdate() and hasta is not None and hasta <= timezone.localtime().time():
        form.add_error('hasta', 'Selecciona una hora de término futura.')
        return False

    fechas = [fecha + timedelta(days=offset) for offset in range((fin - fecha).days + 1)]
    with transaction.atomic():
        for dia in fechas:
            DiaAgenda.bloquear(dia, exclusivo=True)
        if personal:
            reservas = Reserva.objects.filter(id_personal=personal, fecha__range=(fecha, fin)).exclude(
                estado='cancelado',
            ).order_by('fecha', 'hora').values_list('fecha', 'hora', 'id_personal_servicio__duracion_aproximada')
            conflicto = next(
                (dia for dia, hora, minutos in reservas
                 if intervalo_bloqueado(hora, timedelta(minutes=minutos), [(desde, hasta)])),
                None,
            )
            if conflicto is not None:
                form.add_error(None, f'Ya tienes una cita en ese horario el {conflicto:%d/%m/%Y}. Reagéndala antes de bloquearlo.')
                transaction.set_rollback(True)
                return False

        existentes = set(BloqueoAgenda.objects.filter(
            dia_id__in=fechas, personal=personal, desde=desde, hasta=hasta,
        ).values_list('dia_id', flat=True))
        nuevos = [
            BloqueoAgenda(dia_id=dia, personal=personal, desde=desde, hasta=hasta, motivo=datos['motivo'])
            for dia in fechas if dia not in existentes
        ]
        if nuevos:
            BloqueoAgenda.objects.bulk_create(nuevos)
            alcance = f'la disponibilidad de {personal}' if personal else 'la agenda'
            if fecha == fin:
                registrar_accion(request.user, f'Se bloqueó {alcance} para {nuevos[0]}.')
            else:
                intervalo = f'{desde:%H:%M} a {hasta:%H:%M}' if desde is not None else 'todo el día'
                registrar_accion(
                    request.user, f'Se bloqueó {alcance} del {fecha:%d/%m/%Y} al {fin:%d/%m/%Y}, {intervalo}.',
                )
    if not nuevos:
        messages.info(request, 'Ese bloqueo ya está guardado.')
    elif fecha == fin:
        messages.success(request, 'Bloqueo guardado.')
    else:
        messages.success(request, f'Bloqueo guardado del {fecha:%d/%m/%Y} al {fin:%d/%m/%Y}.')
    return True


@never_cache
@requiere_rol(es_profesional)
@require_http_methods(['GET', 'POST'])
def mi_disponibilidad(request):
    if request.method == 'POST' and request.POST.get('fecha_fin'):
        return render(request, 'acceso_denegado.html', status=403)
    personal = request.user.personal
    form = BloqueoAgendaForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid() and _guardar_bloqueos(request, form, personal):
        return redirect('mi_disponibilidad')
    bloqueos = BloqueoAgenda.objects.filter(
        personal=personal, dia_id__gte=timezone.localdate(),
    ).order_by('dia_id', 'desde', 'pk')
    return render(request, 'mi_disponibilidad.html', {
        'form_bloqueo': form, 'bloqueos': Paginator(bloqueos, 10).get_page(request.GET.get('page')),
    })


@never_cache
@requiere_rol(es_profesional)
@require_POST
def quitar_mi_bloqueo(request, pk):
    bloqueo = get_object_or_404(BloqueoAgenda, pk=pk, personal=request.user.personal)
    return _quitar_bloqueo(request, bloqueo, 'mi_disponibilidad')


@never_cache
@requiere_rol(puede_descargar_respaldo)
@require_POST
def descargar_respaldo(request):
    try:
        archivo = TemporaryFile(mode='w+b')
        try:
            escribir_respaldo(archivo)
            archivo.seek(0)
            return FileResponse(
                archivo,
                as_attachment=True,
                filename=f'rg-beauty-respaldo-{timezone.localtime():%Y%m%d-%H%M%S}.json.gz',
                content_type='application/gzip',
            )
        except BaseException:
            archivo.close()
            raise
    except (CommandError, DatabaseError, OSError):
        messages.error(request, 'No se pudo generar el respaldo. Inténtalo nuevamente.')
        return redirect('configuracion_admin')


def _disponibilidad_agenda(inicio, cantidad_dias, personal_id, servicio_id):
    dias = [inicio + timedelta(days=offset) for offset in range(cantidad_dias)]
    asignaciones = ServicioPersonal.objects.order_by()
    if personal_id:
        asignaciones = asignaciones.filter(id_personal_id=personal_id)
    if servicio_id:
        asignaciones = asignaciones.filter(id_servicio_id=servicio_id)
    duraciones = {
        profesional_id: timedelta(minutes=minutos)
        for profesional_id, minutos in asignaciones.values('id_personal_id')
        .annotate(minutos=Min('duracion_aproximada')).order_by('id_personal_id')
        .values_list('id_personal_id', 'minutos')
    }

    horas = [time.fromisoformat(valor) for valor, _ in HORARIOS_DISPONIBLES]
    pendientes = {(dia, hora) for dia in dias for hora in horas}
    bloqueos_por_dia = defaultdict(list)
    bloqueos_personales = defaultdict(list)
    for dia, profesional_id, desde, hasta in BloqueoAgenda.objects.filter(dia_id__in=dias).filter(
        Q(personal__isnull=True) | Q(personal_id__in=duraciones),
    ).values_list(
        'dia_id', 'personal_id', 'desde', 'hasta',
    ):
        if profesional_id is None:
            bloqueos_por_dia[dia].append((desde, hasta))
        else:
            bloqueos_personales[dia, profesional_id].append((desde, hasta))
    duracion_minima = min(duraciones.values(), default=timedelta(minutes=1))
    bloqueados = {
        (dia, hora) for dia, hora in pendientes
        if dia in bloqueos_por_dia and intervalo_bloqueado(hora, duracion_minima, bloqueos_por_dia[dia])
    }
    opciones = list(duraciones.items())
    if bloqueos_personales:
        bloqueados.update(
            (dia, hora) for dia, hora in pendientes
            if all(
                intervalo_bloqueado(hora, duracion, bloqueos_por_dia.get(dia, ()))
                or intervalo_bloqueado(hora, duracion, bloqueos_personales.get((dia, profesional_id), ()))
                for profesional_id, duracion in opciones
            )
        )
    pendientes.difference_update(bloqueados)
    activas = Reserva.objects.filter(fecha__range=(dias[0], dias[-1])).exclude(estado='cancelado').exclude(Reserva.confirmaciones_vencidas())
    ocupacion_parcial = set()
    if len(opciones) > 1:
        # Agrupa por inicio para detectar ocupación aunque otro profesional esté libre.
        turnos = activas.filter(id_personal_id__in=duraciones).order_by().values('fecha', 'hora').annotate(
            minutos=Max('id_personal_servicio__duracion_aproximada'),
        ).values_list('fecha', 'hora', 'minutos')
        for dia, hora_inicio, minutos in turnos:
            fin = datetime.combine(dia, hora_inicio) + timedelta(minutes=minutos)
            ocupacion_parcial.update(
                (dia, hora) for hora in horas
                if hora_inicio <= hora and datetime.combine(dia, hora) < fin
            )

    # Con un profesional libre basta. Consulta el resto solo para los horarios
    # que los primeros profesionales no pudieron cubrir.
    for grupo in (opciones[:8], opciones[8:]):
        if not grupo or not pendientes:
            break
        ocupadas = defaultdict(list)
        reservas = activas.filter(
            id_personal_id__in=[profesional_id for profesional_id, _ in grupo],
        ).values_list(
            'fecha', 'id_personal_id', 'hora', 'id_personal_servicio__duracion_aproximada',
        )
        for dia, profesional_id, hora, minutos in reservas:
            desde = datetime.combine(dia, hora)
            ocupadas[dia, profesional_id].append((desde, desde + timedelta(minutes=minutos)))

        # Basta probar el servicio más corto de cada profesional en ese horario.
        for dia, hora in tuple(pendientes):
            inicio_hora = datetime.combine(dia, hora)
            if any(
                (dia not in bloqueos_por_dia or not intervalo_bloqueado(hora, duracion, bloqueos_por_dia[dia]))
                and not intervalo_bloqueado(hora, duracion, bloqueos_personales.get((dia, profesional_id), ()))
                and all(inicio_hora >= fin or inicio_hora + duracion <= desde
                    for desde, fin in ocupadas.get((dia, profesional_id), ()))
                for profesional_id, duracion in grupo
            ):
                pendientes.remove((dia, hora))

    return [
        {
            'fecha': dia,
            'dia_bloqueado': any(desde is None for desde, _ in bloqueos_por_dia.get(dia, ())),
            'horarios': [
                {
                    'hora': hora,
                    'bloqueado': (dia, hora) in bloqueados,
                    'ocupado': (dia, hora) in pendientes,
                    'ocupado_parcial': (dia, hora) in ocupacion_parcial and (dia, hora) not in pendientes,
                }
                for hora in horas
            ] if opciones else [],
        }
        for dia in dias
    ]


@never_cache
@requiere_rol(es_personal)
def agendar_cita_admin(request):
    correos.cancelar_reservas_vencidas()
    hoy = timezone.localdate()
    fecha_param = request.GET.get('fecha')
    cliente_busqueda = request.GET.get('cliente', '').strip()
    error_filtro = []
    personal_actual = None
    if es_profesional(request.user):
        personal_actual = get_object_or_404(Personal, usuario=request.user)

    try:
        fecha_seleccionada = (
            date.fromisoformat(fecha_param) if fecha_param else hoy
        )
    except ValueError:
        fecha_seleccionada = hoy
        fecha_param = ''
        error_filtro.append('Selecciona una fecha válida.')

    vista = request.GET.get('vista', 'diaria')
    if vista not in {'diaria', 'semanal'}:
        vista = 'diaria'
    ordinal = fecha_seleccionada.toordinal()
    inicio_semana = ordinal - fecha_seleccionada.isoweekday() % 7
    inicio_periodo = date.fromordinal(max(1, inicio_semana)) if vista == 'semanal' else fecha_seleccionada
    fin_periodo = (
        date.fromordinal(min(date.max.toordinal(), inicio_semana + 6))
        if vista == 'semanal' else fecha_seleccionada
    )

    query = Reserva.objects.select_related(
        'id_cliente',
        'id_abono',
        'id_personal',
        'id_personal_servicio__id_servicio',
    ).only(
        'fecha', 'hora', 'estado', 'modalidad_pago', 'precio_acordado',
        'id_cliente__nombre_c', 'id_cliente__telefono', 'id_cliente__correo',
        'id_personal__nombre', 'id_personal_servicio__precio',
        'id_personal_servicio__id_servicio__nombre_s',
        'id_abono__valor', 'id_abono__saldo_pagado', 'id_abono__simulado',
    )

    if personal_actual:
        query = query.filter(id_personal=personal_actual)

    servicios = Servicio.objects.order_by('nombre_s')
    if personal_actual:
        servicios = servicios.filter(
            personal_asignado__id_personal=personal_actual
        ).distinct()

    servicio_filtro = request.GET.get('servicio', '').strip()
    if servicio_filtro:
        if (
            len(servicio_filtro) <= 10
            and servicio_filtro.isascii()
            and servicio_filtro.isdecimal()
            and servicios.filter(pk=int(servicio_filtro)).exists()
        ):
            query = query.filter(
                id_personal_servicio__id_servicio_id=int(servicio_filtro),
            )
        else:
            error_filtro.append('Selecciona un servicio válido.')
            servicio_filtro = ''

    profesionales = Personal.objects.filter(
        servicios_asignados__isnull=False,
    ).distinct().order_by('nombre')
    if personal_actual:
        profesionales = profesionales.filter(pk=personal_actual.pk)
    if servicio_filtro:
        profesionales = profesionales.filter(
            servicios_asignados__id_servicio_id=int(servicio_filtro),
        ).distinct()

    profesional_filtro = request.GET.get('profesional', '').strip()
    if profesional_filtro:
        if (
            len(profesional_filtro) <= 10
            and profesional_filtro.isascii()
            and profesional_filtro.isdecimal()
            and profesionales.filter(pk=int(profesional_filtro)).exists()
        ):
            query = query.filter(id_personal_id=int(profesional_filtro))
        else:
            error_filtro.append(
                'Selecciona un profesional que entregue el servicio elegido.'
            )
            profesional_filtro = ''

    if fecha_param:
        query = query.filter(fecha__range=(inicio_periodo, fin_periodo))
    if cliente_busqueda:
        query = query.filter(id_cliente__nombre_c__icontains=cliente_busqueda)

    estados = Reserva.ESTADOS
    estado_filtro = request.GET.get('estado', '').strip()
    if estado_filtro and estado_filtro in dict(estados):
        query = query.filter(estado=estado_filtro)
    elif estado_filtro:
        error_filtro.append('Selecciona un estado válido.')
        estado_filtro = ''

    pago_filtro = request.GET.get('pago', '')
    if pago_filtro in PAGOS_RESERVA:
        query = query.exclude(estado='cancelado').filter(PAGOS_RESERVA[pago_filtro][1])
    elif pago_filtro:
        error_filtro.append('Selecciona un estado de pago válido.')
        pago_filtro = ''

    filtros_activos = bool(
        fecha_param
        or cliente_busqueda
        or servicio_filtro
        or profesional_filtro
        or estado_filtro
        or pago_filtro
    )
    if error_filtro or not filtros_activos:
        query = query.none()

    disponibilidad = _disponibilidad_agenda(
        inicio_periodo,
        (fin_periodo - inicio_periodo).days + 1,
        personal_actual.pk if personal_actual else (int(profesional_filtro) if profesional_filtro else None),
        int(servicio_filtro) if servicio_filtro else None,
    )
    reservas = Paginator(query.order_by('fecha', 'hora', 'id_personal__nombre', 'pk'), 50)
    return render(request, 'agendar_cita_admin.html', {
        'reservas': reservas.get_page(request.GET.get('page')),
        'disponibilidad': disponibilidad,
        'fecha_seleccionada': fecha_seleccionada if fecha_param else None,
        'vista': vista,
        'cliente_busqueda': cliente_busqueda,
        'servicios': servicios,
        'servicio_filtro': servicio_filtro,
        'profesionales': profesionales,
        'profesional_filtro': profesional_filtro,
        'estado_filtro': estado_filtro,
        'estados': estados,
        'pago_filtro': pago_filtro,
        'opciones_pago': [(clave, etiqueta) for clave, (etiqueta, _) in PAGOS_RESERVA.items()],
        'filtros_activos': filtros_activos,
        'error_filtro': ' '.join(error_filtro),
        'es_profesional_actual': personal_actual is not None,
    })

@never_cache
@requiere_rol(puede_gestionar_citas)
def clientes_admin(request):
    query = request.GET.get('q')
    if query:
        resultados = Cliente.objects.filter(
            Q(nombre_c__icontains=query)
            | Q(correo__icontains=query)
            | Q(telefono__icontains=query)
        )
    else:
        resultados = Cliente.objects.all()
    resultados = resultados.annotate(
        cantidad_reservas=Count('reservas', distinct=True),
    ).order_by('nombre_c', 'id_cliente')

    paginator = Paginator(resultados, 10)  # 10 RESULTADOS PAGINA
    page_number = request.GET.get('page') # NUMERO PAGINA
    page_obj = paginator.get_page(page_number)

    return render(request, 'clientes_admin.html', {'clientes': page_obj, 'busqueda': query or ''})

@never_cache
@requiere_rol(es_admin)
def servicios_admin(request):
    busqueda = request.GET.get('q', '').strip()
    filtros = FiltrosServiciosForm(request.GET)
    servicios = Servicio.objects.select_related('categoria')
    asignaciones = ServicioPersonal.objects.filter(id_servicio_id=OuterRef('pk'))
    if busqueda:
        servicios = servicios.filter(
            Q(nombre_s__icontains=busqueda)
            | Q(categoria__nombre__icontains=busqueda)
            | Exists(asignaciones.filter(id_personal__nombre__icontains=busqueda))
        )
    if filtros.is_valid():
        if categoria := filtros.cleaned_data['categoria']:
            servicios = servicios.filter(categoria=categoria)
        if profesional := filtros.cleaned_data['profesional']:
            servicios = servicios.filter(Exists(asignaciones.filter(id_personal=profesional)))
    else:
        servicios = servicios.none()
    servicios = servicios.annotate(
        precio_minimo=Min('personal_asignado__precio'),
        precio_maximo=Max('personal_asignado__precio'),
    ).prefetch_related(
        'personal_asignado__id_personal',
    ).order_by('nombre_s')
    
    paginator = Paginator(servicios, 4)  # 4 RESULTADOS PAGINA
    page_number = request.GET.get('page') # NUMERO PAGINA
    page_obj = paginator.get_page(page_number)

    return render(request, 'servicios_admin.html', {
        'servicios': page_obj, 'busqueda': busqueda, 'filtros': filtros,
    })

@never_cache
@requiere_rol(es_admin)
def profesionales_admin(request):
    busqueda = request.GET.get('q', '').strip()
    filtros = FiltrosProfesionalesForm(request.GET)
    profesionales = Personal.objects.select_related('id_rol', 'usuario').prefetch_related('usuario__groups').order_by('nombre')
    if busqueda:
        profesionales = profesionales.filter(
            Q(nombre__icontains=busqueda) | Q(id_rol__nombre_rol__icontains=busqueda)
        )
    if filtros.is_valid():
        if cargo := filtros.cleaned_data['cargo']:
            profesionales = profesionales.filter(id_rol=cargo)
    else:
        profesionales = profesionales.none()
    paginator = Paginator(profesionales, 10)  # 10 RESULTADOS PAGINA
    page_number = request.GET.get('page') # NUMERO PAGINA
    page_obj = paginator.get_page(page_number)
    puede_administrar_duena = puede_asignar_duena(request.user)
    for profesional in page_obj:
        usuario = profesional.usuario
        acceso_protegido = bool(
            usuario and (
                usuario.is_superuser and not request.user.is_superuser
                or es_duena(usuario) and not puede_administrar_duena
            )
        )
        profesional.puede_editar = not acceso_protegido or profesional.usuario_id == request.user.pk
        profesional.puede_eliminar = not acceso_protegido and (
            usuario is None or not usuario.is_superuser and usuario.pk != request.user.pk
        )
    return render(request, 'profesionales_admin.html', {
        'profesionales': page_obj,
        'busqueda': busqueda,
        'filtros': filtros,
    })

@never_cache
@requiere_rol(es_admin)
def profesional_crear(request):
    opciones = {'puede_otorgar_accesos': True, 'puede_asignar_duena': puede_asignar_duena(request.user)}

    if request.method == 'POST':
        form = PersonalForm(
            request.POST,
            **opciones,
        )
        if form.is_valid():
            with transaction.atomic():
                personal = form.save(commit=False)
                usuario = get_user_model().objects.create_user(
                    username=personal.nombre, password=form.cleaned_data['password'],
                    email=form.cleaned_data['correo_acceso'],
                )
                nivel = form.cleaned_data.get('nivel_acceso')
                if nivel:
                    grupo, _ = Group.objects.get_or_create(name=nivel)
                    usuario.groups.add(grupo)
                    registrar_accion(request.user, f'Se asignaron permisos de {nivel} a {usuario.get_username()}.')

                personal.usuario = usuario
                personal.save()
                invitacion_encolada = correos.encolar_invitacion(usuario) if not nivel and usuario.email else False

            registrar_accion(
                request.user,
                f'Se creó el profesional "{personal.nombre}".',
            )
            messages.success(
                request,
                'El profesional se creó correctamente y ya puede asignarse a un servicio.',
            )
            if invitacion_encolada:
                messages.info(request, 'El correo de confirmación quedó en cola.')
            elif not nivel and not usuario.email:
                messages.info(request, 'Agrega el correo en la ficha del profesional para enviarle el enlace de confirmación.')
            return redirect('servicio_crear')
    else:
        form = PersonalForm(**opciones)
    return render(request, 'personal_form.html', {
        'form': form,
        'titulo': 'Crear profesional',
        'accion': 'Guardar profesional',
    })

@never_cache
@requiere_rol(es_admin)
def profesionales_editar(request, pk):
    profesional = get_object_or_404(Personal.objects.select_related('usuario'), pk=pk)
    usuario = profesional.usuario
    if usuario and usuario.is_superuser and not request.user.is_superuser:
        return render(request, 'acceso_denegado.html', status=403)
    permite_duena = puede_asignar_duena(request.user)
    if usuario and es_duena(usuario) and not permite_duena:
        return render(request, 'acceso_denegado.html', status=403)
    puede_otorgar_accesos = bool(usuario and not usuario.is_superuser)
    nivel_actual = grupo_acceso(usuario) if usuario else ''
    opciones_formulario = {
        'instance': profesional, 'puede_otorgar_accesos': puede_otorgar_accesos,
        'puede_asignar_duena': permite_duena,
        'initial': {'nivel_acceso': nivel_actual, 'correo_acceso': usuario.email if usuario else ''},
    }
    if request.method == 'POST':
        if request.POST.get('accion') == 'reenviar_invitacion':
            if usuario and correos.encolar_invitacion(usuario):
                messages.success(request, 'Se programó un nuevo correo de confirmación.')
            else:
                messages.info(request, 'El enlace no está disponible o ya se solicitó. Espera un minuto antes de reintentar.')
            return redirect('profesionales_editar', pk=pk)
        form = PersonalUpdateForm(request.POST, **opciones_formulario)
        if form.is_valid():
            with transaction.atomic():
                profesional = form.save()
                if usuario and 'nombre' in form.changed_data:
                    usuario.username = profesional.nombre
                    usuario.save(update_fields=['username'])
                if usuario and 'correo_acceso' in request.POST and 'correo_acceso' in form.changed_data:
                    usuario.email = form.cleaned_data['correo_acceso']
                    usuario.save(update_fields=['email'])
                    registrar_accion(request.user, f'Se actualizó el correo de recuperación de {usuario.get_username()}.')
                if puede_otorgar_accesos and 'nivel_acceso' in request.POST and 'nivel_acceso' in form.changed_data:
                    nivel = form.cleaned_data['nivel_acceso']
                    usuario.groups.remove(*Group.objects.filter(name__in=GRUPOS_ACCESO))
                    if nivel:
                        grupo, _ = Group.objects.get_or_create(name=nivel)
                        usuario.groups.add(grupo)
                    if usuario.is_staff:
                        usuario.is_staff = False
                        usuario.save(update_fields=['is_staff'])
                    registrar_accion(
                        request.user,
                        f'Se asignaron permisos de {nivel or "Profesional"} a {usuario.get_username()}.',
                    )
                registrar_accion(request.user, f'Se actualizó el profesional "{profesional.nombre}".')
            messages.success(request, 'El profesional se actualizó correctamente.')
            return redirect('profesionales_admin')
    else:
        form = PersonalUpdateForm(**opciones_formulario)
    return render(request, 'personal_form.html', {
        'form': form,
        'titulo': 'Editar profesional',
        'accion': 'Guardar cambios',
        'profesional': profesional,
        'nivel_actual': nivel_actual or 'Profesional',
        'puede_reenviar_invitacion': puede_confirmar_profesional(usuario),
    })

@never_cache
@requiere_rol(es_admin)
def profesional_eliminar(request, pk):
    profesional = get_object_or_404(Personal, pk=pk)
    usuario = profesional.usuario
    if usuario and (
        usuario.pk == request.user.pk
        or usuario.is_superuser
        or es_duena(usuario) and not puede_asignar_duena(request.user)
    ):
        return render(request, 'acceso_denegado.html', status=403)
    if request.method == 'GET':
        return render(request, 'forms/profesionales_eliminar.html', {
            'profesional': profesional,
        })
    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])

    if Reserva.objects.filter(id_personal=profesional).exists():
        messages.error(
            request,
            'No se puede eliminar este profesional porque tiene reservas asociadas. '
            'Primero gestiona o elimina esas reservas.',
        )
        return redirect('profesionales_admin')

    nombre_profesional = profesional.nombre
    with transaction.atomic():
        ServicioPersonal.objects.filter(id_personal=profesional).delete()
        RegistrosAuditoria.objects.filter(
            id_personal=profesional,
        ).update(id_personal=None)
        profesional.delete()
        if usuario:
            usuario.delete()
        registrar_accion(request.user, f'Se eliminó el profesional "{nombre_profesional}".')

    messages.success(request, 'El profesional se eliminó correctamente.')
    return redirect('profesionales_admin')

@never_cache
@requiere_rol(es_admin)
def rol_crear(request):
    if request.method == 'POST':
        form = RolForm(request.POST)
        if form.is_valid():
            rol = form.save()
            registrar_accion(
                request.user,
                f'Se creó el rol "{rol.nombre_rol}".',
            )
            messages.success(
                request,
                'El cargo o especialidad se creó. Ahora puedes registrar al profesional.',
            )
            return redirect('profesional_crear')
    else:
        form = RolForm()
    return render(request, 'rol_form.html', {'form': form})

@never_cache
@requiere_rol(es_admin)
def servicio_crear(request):
    if request.method == 'POST':
        form = ServicioForm(request.POST, request.FILES)
        if form.is_valid():
            with transaction.atomic():
                servicio = form.save()
                form.save_asignacion(servicio)
                form.guardar_foto(servicio)
            registrar_accion(
                request.user,
                f'Se creó el servicio "{servicio.nombre_s}".',
            )
            messages.success(request, 'El servicio se creó correctamente.')
            return redirect('servicios_admin')
    else:
        form = ServicioForm()
    return render(request, 'servicio_form.html', {
        'form': form,
        'titulo': 'Agregar servicio',
        'accion': 'Crear servicio',
    })

@never_cache
@requiere_rol(es_admin)
def servicio_editar(request, pk):
    servicios = Servicio.objects.annotate(tiene_foto=Exists(FotoServicio.objects.filter(servicio_id=OuterRef('pk'))))
    servicio = get_object_or_404(servicios, pk=pk)
    if request.method == 'POST':
        form = ServicioForm(request.POST, request.FILES, instance=servicio)
        if form.is_valid():
            with transaction.atomic():
                servicio = form.save()
                form.save_asignacion(servicio)
                form.guardar_foto(servicio)
            registrar_accion(
                request.user,
                f'Se actualizó el servicio "{servicio.nombre_s}".',
            )
            messages.success(request, 'El servicio se actualizó correctamente.')
            return redirect('servicios_admin')
    else:
        form = ServicioForm(instance=servicio)
    return render(request, 'servicio_form.html', {
        'form': form,
        'titulo': 'Editar servicio',
        'accion': 'Guardar cambios',
        'servicio': servicio,
        })

@never_cache
@requiere_rol(puede_gestionar_citas)
def editar_cliente(request, pk):
    acceso_completo = es_admin(request.user)
    if request.method == 'POST':
        with transaction.atomic():
            cliente = get_object_or_404(Cliente.objects.select_for_update(), pk=pk)
            telefono_anterior = cliente.telefono_identidad
            form = ClienteUpdateForm(request.POST, instance=cliente, editar_telefono=acceso_completo)
            if form.is_valid():
                cliente_actualizado = form.guardar_contacto()
                if cliente_actualizado is None:
                    return render(request, 'forms/editar_clientes.html', {'form': form, 'cliente': cliente})
                cliente = cliente_actualizado
                usuario = cliente.usuario
                cambio_telefono = acceso_completo and form.cleaned_data['telefono'][1:] != telefono_anterior
                if cambio_telefono and usuario and not es_personal(usuario):
                    usuario.set_unusable_password()
                    usuario.save(update_fields=['password'])
                registrar_accion(request.user, f'Se actualizó el cliente "{cliente.nombre_c}".')
                messages.success(request, 'El cliente se actualizó correctamente.')
                return redirect('clientes_admin')
    else:
        cliente = get_object_or_404(Cliente, pk=pk)
        form = ClienteUpdateForm(instance=cliente, editar_telefono=acceso_completo)
    return render(request, 'forms/editar_clientes.html', {'form': form, 'cliente': cliente})

@never_cache
@requiere_rol(es_admin)
def servicio_eliminar(request, pk):
    servicio = get_object_or_404(Servicio, pk=pk)
    if request.method == 'GET':
        return render(request, 'forms/servicio_eliminar.html', {
            'servicio': servicio,
        })
    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])
    try:
        servicio.delete()
    except ProtectedError:
        messages.error(
            request,
            'No se puede eliminar este servicio porque tiene reservas asociadas. '
            'Primero gestiona o elimina esas reservas.',
        )
    else:
        registrar_accion(
            request.user,
            f'Se eliminó el servicio "{servicio.nombre_s}".',
        )
        messages.success(request, 'El servicio se eliminó correctamente.')
    return redirect('servicios_admin')


@never_cache
@requiere_rol(es_admin)
def categoria_servicio_crear(request):
    if request.method == 'POST':
        form = CategoriaServicioForm(request.POST)
        if form.is_valid():
            categoria = form.save()
            registrar_accion(
                request.user,
                f'Se creó la categoría "{categoria.nombre}".',
            )
            messages.success(
                request,
                'La categoría se creó correctamente. Ya puedes asignarla al servicio.',
            )
            return redirect('servicio_crear')
    else:
        form = CategoriaServicioForm()
    return render(request, 'categoria_servicio_form.html', {
        'form': form,
    })

@never_cache
@requiere_rol(es_admin)
def notificaciones_admin(request):
    estados = CorreoAgenda.Estado.choices
    estado = request.GET.get('estado', '')
    registros = CorreoAgenda.objects.select_related('cliente').order_by('-creado', '-pk')
    lectura = LecturaNotificaciones.objects.filter(usuario=request.user).first()
    desde, hasta = request.session.get('notificaciones_recien_leidas', ('', ''))
    recien_leidas = request.GET.get('lectura') == 'recientes' and bool(hasta)
    if recien_leidas:
        registros = registros.filter(creado__lte=parse_datetime(hasta))
        if desde:
            registros = registros.filter(creado__gt=parse_datetime(desde))
    if estado in CorreoAgenda.Estado.values:
        registros = registros.filter(estado=estado)
    return render(request, 'notificaciones_admin.html', {
        'correos': Paginator(registros, 15).get_page(request.GET.get('page')),
        'correo_disponible': correos.correo_disponible(),
        'estados_correo': estados,
        'estado_correo': estado,
        'consumo_correos': correos.consumo_diario(),
        'leidas_hasta': lectura.leidas_hasta if lectura else None,
        'recien_leidas': recien_leidas,
    })


@never_cache
@requiere_rol(es_admin)
@require_POST
def leer_notificaciones(request):
    with transaction.atomic():
        lectura, creada = LecturaNotificaciones.objects.select_for_update().get_or_create(
            usuario=request.user, defaults={'leidas_hasta': timezone.now},
        )
        anterior = '' if creada else lectura.leidas_hasta.isoformat()
        if not creada:
            lectura.leidas_hasta = timezone.now()
            lectura.save(update_fields=['leidas_hasta'])
    request.session['notificaciones_recien_leidas'] = [anterior, lectura.leidas_hasta.isoformat()]
    return redirect(f"{reverse('notificaciones_admin')}?lectura=recientes")


@csrf_exempt
@require_POST
def ejecutar_correos_programados(request):
    token = settings.CORREOS_TAREA_TOKEN
    if not token or not constant_time_compare(request.headers.get('Authorization', ''), f'Bearer {token}'):
        return HttpResponse(status=403)
    correos.cancelar_reservas_vencidas()
    if not correos.correo_disponible():
        return HttpResponse(status=503)
    return JsonResponse({'enviados': correos.procesar_correos(limite=4)})

@never_cache
@requiere_rol(es_admin)
def auditoria_admin(request):
    tipos = {
        'creacion': ('Creación', Q(accion__istartswith='Se creó ')),
        'modificacion': ('Modificación', Q(accion__istartswith='Se actualizó ') | Q(accion__istartswith='Se cambió ')),
        'reagendamiento': ('Reagendamiento', Q(accion__istartswith='Se reagendó la reserva ')),
        'cancelacion': ('Cancelación', Q(accion__istartswith='Se canceló la reserva.')),
        'reactivacion': ('Reactivación', Q(accion__istartswith='Se reactivó la reserva.')),
        'pago': ('Pagos', Q(accion__istartswith='Se registró un ', reserva_numero__isnull=False)),
        'eliminacion': ('Eliminación', Q(accion__istartswith='Se eliminó ')),
    }
    tipo = request.GET.get('tipo', '')
    numero = request.GET.get('reserva', '').strip()
    auditoria = (
        RegistrosAuditoria.objects.select_related('id_personal', 'cliente_responsable').order_by('-fecha', '-pk')
        .annotate(tipo=Case(
            *(When(condicion, then=Value(etiqueta)) for etiqueta, condicion in tipos.values()),
            default=Value('Otra acción'),
        ))
    )
    if tipo in tipos:
        auditoria = auditoria.filter(tipos[tipo][1])
    else:
        tipo = ''
    if 0 < len(numero) <= 10 and numero.isascii() and numero.isdecimal() and 0 < int(numero) <= 2147483647:
        numero = str(int(numero))
        anteriores = (
            Q(accion__startswith=f'Se creó la reserva #{numero}.')
            | Q(accion__startswith=f'Se actualizó la reserva #{numero}.')
            | Q(accion__startswith=f'Se eliminó la reserva #{numero}.')
        )
        auditoria = auditoria.filter(Q(reserva_numero=numero) | anteriores)
    else:
        numero = ''

    page_obj = Paginator(auditoria, 10).get_page(request.GET.get('page'))
    filas = []
    for registro in page_obj:
        detalle = registro.accion
        responsable = registro.responsable or (registro.id_personal.nombre if registro.id_personal_id else '')
        if registro.cliente_responsable_id:
            separador = ' · Reserva de ' if responsable == 'Mercado Pago' else ' · '
            responsable += separador + registro.cliente_responsable.nombre_c
        if not responsable:
            accion, separador, usuario = detalle.rpartition(' · Usuario: ')
            if separador and accion.endswith('.') and usuario:
                detalle, responsable = accion, usuario
        filas.append({
            'tipo': registro.tipo,
            'detalle': detalle,
            'responsable': responsable,
            'reserva_numero': registro.reserva_numero,
            'fecha': registro.fecha,
        })

    return render(request, 'auditoria_admin.html', {
        'registros_auditoria': page_obj,
        'filas_auditoria': filas,
        'tipos_auditoria': [(clave, etiqueta) for clave, (etiqueta, _) in tipos.items()],
        'tipo_filtro': tipo,
        'reserva_filtro': numero,
    })


#MANEJO LOGIN Y LOGOUT 

def acceso_denegado(request):
    return render(request, 'acceso_denegado.html')


@require_http_methods(['GET', 'HEAD'])
def acceso(request):
    if request.user.is_authenticated:
        return redirect(
            'agendar_cita_admin' if es_personal(request.user) else 'agendar_cita'
        )
    if request.GET.get('tipo') == 'equipo':
        return login_view(request)
    return login_cliente(request)


def _destino_login(request):
    destino = request.POST.get('next') or request.GET.get('next', '')
    if destino.startswith('/') and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
    ):
        return destino
    return ''


@never_cache
def login_view(request):
    destino = _destino_login(request)
    if request.user.is_authenticated:
        if es_personal(request.user):
            return redirect(destino or 'agendar_cita_admin')
        return redirect('home')

    if request.method == 'POST':
        form = AutenticacionForm(request.POST)
        if form.is_valid():
            nombre = nombre_login_equipo(form.cleaned_data['nombre'])
            password = form.cleaned_data['password']
            user = authenticate(request, username=nombre, password=password)
            if user is not None and es_personal(user):
                login(request, user)
                request.session.set_expiry(settings.SESSION_COOKIE_AGE if form.cleaned_data['recordar_sesion'] else 0)
                messages.success(request, 'Sesión iniciada correctamente.')
                return redirect(destino or 'agendar_cita_admin')
            messages.error(
                request,
                'Nombre de usuario o contraseña incorrectos.',
            )
    else:
        form = AutenticacionForm()
    return render(request, 'login_admin.html', {'form': form, 'next': destino, 'tipo_acceso': 'equipo'})


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
@sensitive_post_parameters('invitacion')
def confirmar_cuenta_profesional(request):
    if request.user.is_authenticated:
        return render(request, 'confirmar_cuenta_profesional.html', {'sesion_abierta': True})
    if request.method != 'POST':
        return render(request, 'confirmar_cuenta_profesional.html', {
            'acceso_directo': request.headers.get('Sec-Fetch-User') == '?1',
        })

    identificador, _, token = request.POST.get('invitacion', '').partition(':')
    if identificador.isascii() and identificador.isdecimal() and len(identificador) <= 18 and len(token) <= 80:
        with transaction.atomic():
            usuario = get_user_model().objects.select_for_update().filter(pk=identificador).first()
            if puede_confirmar_profesional(usuario) and token_invitacion.check_token(usuario, token):
                ConfirmacionProfesional.objects.create(usuario=usuario)
                login(request, usuario, backend='django.contrib.auth.backends.ModelBackend')
                request.session.set_expiry(0)
                messages.success(request, 'Cuenta profesional confirmada. Ya puedes usar tu agenda.')
                return redirect('agendar_cita_admin')
    return render(request, 'confirmar_cuenta_profesional.html', {'invitacion_invalida': True}, status=400)


_SESION_SMS = 'codigo_cliente_sms'


def _cliente_para_sms(telefono):
    cliente = clientes_por_telefono_chileno(telefono).select_related('usuario').filter(
        usuario__is_active=True, usuario__is_staff=False,
    ).first()
    if cliente and not es_personal(cliente.usuario):
        return cliente
    return None


def _iniciar_codigo_cliente(request, flujo, telefono, datos, *, enviar=True):
    referencia = sms.emitir_codigo(telefono) if enviar else ''
    request.session[_SESION_SMS] = {
        'flujo': flujo, 'telefono': telefono, 'datos': datos, 'referencia': referencia,
    }


@never_cache
@require_http_methods(['GET', 'POST'])
@sensitive_post_parameters('codigo')
def verificar_codigo(request):
    pendiente = request.session.get(_SESION_SMS)
    if not pendiente:
        return redirect('login_cliente')
    flujo, telefono, datos, referencia = (
        pendiente['flujo'], pendiente['telefono'], pendiente['datos'], pendiente['referencia'],
    )
    if flujo == 'telefono':
        if not es_cliente(request.user) or request.user.pk != datos['usuario']:
            request.session.pop(_SESION_SMS, None)
            return redirect('login_cliente')
    elif request.user.is_authenticated:
        request.session.pop(_SESION_SMS, None)
        return redirect('acceso')

    formulario = CodigoReservaClienteForm if flujo == 'reserva' else CodigoClienteForm
    form = formulario(initial={'recordar_sesion': datos.get('recordar_sesion', False)})
    if request.method == 'POST' and request.POST.get('accion') == 'reenviar':
        if flujo == 'reserva':
            datos['recordar_sesion'] = request.POST.get('recordar_sesion') == 'on'
            request.session.modified = True
        try:
            _iniciar_codigo_cliente(request, flujo, telefono, datos, enviar=bool(referencia))
        except sms.ErrorSMS as error:
            messages.error(request, str(error))
        else:
            if sms.modo_consola():
                messages.info(request, 'Si el número está asociado a una cuenta, el nuevo código aparecerá en la terminal.')
            else:
                messages.info(request, 'Si el número puede recibir el código, te llegará un nuevo SMS.')
        return redirect('verificar_codigo')
    if request.method == 'POST':
        form = formulario(request.POST)
        if form.is_valid() and sms.consumir_codigo(telefono, referencia, form.cleaned_data['codigo']):
            request.session.pop(_SESION_SMS, None)
            if flujo == 'reserva':
                reserva_form = ReservaClienteForm(datos)
                if reserva_form.is_valid():
                    return _guardar_cita_cliente(
                        request, reserva_form, recordar_sesion=form.cleaned_data['recordar_sesion'],
                    )
                return render(request, 'agendar_cita_cliente.html', {'form': reserva_form})
            if flujo == 'telefono':
                return _confirmar_cambio_telefono(request, datos)
            cliente = _cliente_para_sms(telefono)
            if cliente and cliente.pk == datos['cliente'] and cliente.usuario_id == datos['usuario']:
                _iniciar_sesion_cliente(request, cliente.usuario, recordar_sesion=datos.get('recordar_sesion', False))
                return redirect(datos['next'] or 'ver_citas_cliente')
            messages.error(request, 'Vuelve a ingresar tu celular para solicitar otro código.')
            return redirect('login_cliente')
        if form.is_valid():
            form.add_error('codigo', 'El código es incorrecto, venció o alcanzaste el límite de intentos.')

    titulo, volver = {
        'login': ('Ingresa el código SMS', 'login_cliente'),
        'reserva': ('Verifica tu celular para reservar', 'agendar_cita'),
        'telefono': ('Verifica tu nuevo celular', 'mi_cuenta'),
    }[flujo]
    return render(request, 'verificar_codigo_cliente.html', {
        'form': form,
        'titulo_sms': titulo,
        'volver_sms': reverse(volver),
        'ayuda_sms': 'Si el número está asociado a una cuenta, llegará un SMS al celular terminado en'
        if flujo == 'login' else 'Enviamos un SMS al celular terminado en',
        'ultimos_digitos': telefono[-4:],
        'sms_en_consola': sms.modo_consola(),
    })

@require_POST
def logout_view(request):
    logout(request)
    return redirect('home')

@never_cache
@require_http_methods(['GET', 'POST'])
def login_cliente(request):
    destino = _destino_login(request)
    if es_personal(request.user):
        return redirect('agendar_cita_admin')
    if es_cliente(request.user):
        return redirect(destino or 'ver_citas_cliente')

    if request.method == 'POST':
        form = AutenticacionClienteForm(request.POST)
        if form.is_valid():
            telefono = form.cleaned_data['telefono']
            cliente = _cliente_para_sms(telefono)
            datos = {
                'next': destino, 'cliente': cliente.pk if cliente else None,
                'usuario': cliente.usuario_id if cliente else None,
                'recordar_sesion': form.cleaned_data['recordar_sesion'],
            }
            try:
                _iniciar_codigo_cliente(request, 'login', telefono, datos, enviar=cliente is not None)
            except sms.ErrorSMS as error:
                form.add_error(None, str(error))
            else:
                return redirect('verificar_codigo')
    else:
        form = AutenticacionClienteForm()
    return render(request, 'login_cliente.html', {
        'form': form, 'next': destino, 'tipo_acceso': 'cliente', 'sms_en_consola': sms.modo_consola(),
    })

def registro_cliente(request):
    return redirect('login_cliente')

@never_cache
@user_passes_test(es_cliente, login_url='login_cliente')
def mi_cuenta(request):
    cliente = get_object_or_404(Cliente, usuario=request.user)
    if request.method == 'POST':
        form = ClienteUpdateForm(request.POST, instance=cliente)
        if form.is_valid():
            telefono = form.cleaned_data['telefono']
            if telefono[1:] != cliente.telefono_identidad:
                datos = {
                    'usuario': request.user.pk, 'identidad_anterior': cliente.telefono_identidad,
                    'contacto': form.cleaned_data,
                }
                try:
                    _iniciar_codigo_cliente(request, 'telefono', telefono, datos)
                except sms.ErrorSMS as error:
                    form.add_error(None, str(error))
                else:
                    return redirect('verificar_codigo')
            else:
                with transaction.atomic():
                    vigente = get_object_or_404(Cliente.objects.select_for_update(), pk=cliente.pk, usuario=request.user)
                    if vigente.telefono_identidad != cliente.telefono_identidad:
                        messages.error(request, 'Tu celular cambió. Revisa tus datos e intenta de nuevo.')
                        return redirect('mi_cuenta')
                    if form.guardar_contacto() is not None:
                        messages.success(request, 'Datos actualizados correctamente.')
                        return redirect('mi_cuenta')
    else:
        form = ClienteUpdateForm(instance=cliente)
    return render(request, 'mi_cuenta.html', {'form': form, 'cliente': cliente})


def _confirmar_cambio_telefono(request, datos):
    with transaction.atomic():
        cliente = get_object_or_404(Cliente.objects.select_for_update(), usuario=request.user)
        if cliente.telefono_identidad != datos['identidad_anterior']:
            messages.error(request, 'Tu celular cambió. Revisa tus datos e intenta de nuevo.')
            return redirect('mi_cuenta')
        form = ClienteUpdateForm(datos['contacto'], instance=cliente)
        if not form.is_valid() or form.guardar_contacto() is None:
            return render(request, 'mi_cuenta.html', {'form': form, 'cliente': cliente})
        usuario = cliente.usuario
        usuario.set_unusable_password()
        usuario.save(update_fields=['password'])
    update_session_auth_hash(request, usuario)
    messages.success(request, 'Tu nuevo celular quedó verificado y tus datos se actualizaron.')
    return redirect('mi_cuenta')

@never_cache
@user_passes_test(es_cliente, login_url='login_cliente')
def eliminar_cuenta_cliente(request):
    if request.method == 'GET':
        return render(request, 'forms/eliminar_cuenta_cliente.html', {
            'cliente': get_object_or_404(Cliente, usuario=request.user),
        })
    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])

    with transaction.atomic():
        cliente = get_object_or_404(Cliente.objects.select_for_update(), usuario=request.user)
        reservas = Reserva.objects.filter(id_cliente=cliente)
        if reservas.exclude(estado='cancelado').exists():
            messages.error(request, 'Cancela tus reservas pendientes o confirmadas antes de eliminar tu cuenta.')
            return redirect('mi_cuenta')

        usuario = cliente.usuario
        if reservas.exists():
            cliente.nombre_c = 'Cuenta eliminada'
            cliente.telefono = ''
            cliente.correo = ''
            cliente.usuario = None
            cliente.save(update_fields=['nombre_c', 'telefono', 'correo', 'usuario'])
            cliente.notificaciones.all().delete()
            cliente.correoagenda_set.all().delete()
        else:
            cliente.delete()
        usuario.delete()

    logout(request)
    messages.success(request, 'La cuenta se eliminó correctamente.')
    return redirect('home')
