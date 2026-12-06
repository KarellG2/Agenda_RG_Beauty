from agenda.models import Personal, RegistrosAuditoria, Reserva
from django.utils.text import Truncator


def registrar_accion(usuario, accion):
    personal = Personal.objects.filter(usuario=usuario).first()
    accion = accion.strip()
    if personal is None:
        accion = f'{accion} · Usuario: {usuario.get_username()}'
    return RegistrosAuditoria.objects.create(
        accion=Truncator(accion).chars(RegistrosAuditoria._meta.get_field('accion').max_length),
        id_personal=personal,
    )


def registrar_accion_reserva(reserva, accion, *, usuario=None):
    cliente = reserva.id_cliente
    if usuario is None:
        responsable = 'Mercado Pago'
    elif usuario.pk == cliente.usuario_id:
        responsable = 'Cliente'
    else:
        cliente = None
        personal = getattr(usuario, 'personal', None)
        responsable = personal.nombre if personal else usuario.get_username()

    return RegistrosAuditoria.objects.create(
        accion=Truncator(accion).chars(RegistrosAuditoria._meta.get_field('accion').max_length),
        reserva_numero=reserva.pk,
        responsable=responsable,
        cliente_responsable=cliente,
    )


def registrar_pago_reserva(reserva, importe, *, usuario=None, saldo=False):
    if saldo:
        tipo = 'pago del saldo'
    elif reserva.modalidad_pago == Reserva.ModalidadPago.TOTAL or reserva.saldo_restante <= 0:
        tipo = 'pago total'
    else:
        tipo = 'abono'

    if usuario is None:
        origen = 'validado por Mercado Pago'
    elif reserva.id_abono.simulado:
        origen = 'simulado'
    else:
        origen = 'registrado manualmente'

    registrar_accion_reserva(reserva, f'Se registró un {tipo} de {importe:.2f} CLP ({origen}).', usuario=usuario)
