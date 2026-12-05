from datetime import time, timedelta
from decimal import Decimal
from secrets import randbelow
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from agenda.models import (
    CategoriaServicio,
    Cliente,
    ConfiguracionAbono,
    PagoAbono,
    Personal,
    RegistrosAuditoria,
    Reserva,
    Rol,
    Servicio,
    ServicioPersonal,
)


MARCA_DEMO = 'Se completó la carga inicial de datos ficticios de RG Beauty.'

CATALOGO = (
    ('Uñas', 'Manicurista', 'Clara Lagos', 'Manicure permanente', 'Manicure con esmaltado permanente.', 45, '15000'),
    ('Bienestar', 'Masoterapeuta', 'Elena Valle', 'Masaje de relajación', 'Masaje suave de espalda y hombros.', 60, '24000'),
    ('Cuidado facial', 'Cosmetóloga', 'Sara Molina', 'Limpieza facial', 'Limpieza e hidratación para el rostro.', 60, '19000'),
)

CLIENTES = (
    ('Lucía Arroyo', None, 'lucia.arroyo'),
    ('Natalia Vega', '+56900002702', 'natalia.vega'),
    ('Marisol Soto', '+56900002703', 'marisol.soto'),
    ('Daniela Villar', '+56900002704', 'daniela.villar'),
)

# Días desde hoy, hora, índice de cliente, índice de servicio, estado y modalidad.
CITAS = (
    (0, time(10), 0, 0, 'pendiente', ''),
    (0, time(14), 1, 1, 'confirmado', Reserva.ModalidadPago.TOTAL),
    (1, time(10), 0, 0, 'confirmado', Reserva.ModalidadPago.ABONO),
    (1, time(12), 0, 1, 'pendiente', ''),
    (2, time(11), 2, 2, 'confirmado', Reserva.ModalidadPago.TOTAL),
    (3, time(15), 3, 0, 'cancelado', ''),
    (5, time(10), 1, 1, 'pendiente', ''),
    (7, time(14), 2, 2, 'cancelado', ''),
)


class Command(BaseCommand):
    help = 'Carga datos ficticios de demostración una vez por base de datos.'

    @transaction.atomic
    def handle(self, *args, **options):
        configuracion, _ = ConfiguracionAbono.objects.select_for_update().get_or_create(pk=1)
        if RegistrosAuditoria.objects.filter(accion=MARCA_DEMO).exists():
            self.stdout.write('Los datos ficticios ya están cargados.')
            return

        asignaciones = []
        for categoria, cargo, nombre, titulo, descripcion, minutos, precio in CATALOGO:
            categoria_obj, _ = CategoriaServicio.objects.get_or_create(nombre=categoria)
            rol, _ = Rol.objects.get_or_create(nombre_rol=cargo, defaults={'descripcion': cargo})
            profesional = Personal.objects.create(
                nombre=nombre,
                credenciales=cargo,
                años_experiencia=4,
                id_rol=rol,
            )
            servicio = Servicio.objects.create(
                nombre_s=titulo, descripcion=descripcion, categoria=categoria_obj,
            )
            asignaciones.append(ServicioPersonal.objects.create(
                id_personal=profesional, id_servicio=servicio,
                duracion_aproximada=minutos, precio=Decimal(precio),
            ))
            RegistrosAuditoria.objects.create(accion=f'Se creó el servicio de demostración «{titulo}».')

        clientes = [
            Cliente.objects.create(
                nombre_c=nombre,
                telefono=telefono or f'+569001{randbelow(100000):05d}',
                correo=f'{correo}@example.invalid',
            )
            for nombre, telefono, correo in CLIENTES
        ]
        cliente_acceso = clientes[0]
        cliente_acceso.usuario = get_user_model().objects.create_user(
            username=f'cliente_demo_{uuid4().hex}',
            email=cliente_acceso.correo,
            password=cliente_acceso.telefono,
        )
        cliente_acceso.save(update_fields=['usuario'])

        hoy = timezone.localdate()
        for dia, hora, cliente, servicio, estado, modalidad in CITAS:
            asignacion = asignaciones[servicio]
            reserva = Reserva(
                id_cliente=clientes[cliente], id_personal=asignacion.id_personal,
                id_personal_servicio=asignacion, fecha=hoy + timedelta(days=dia),
                hora=hora, estado=estado, modalidad_pago=modalidad,
            )
            if modalidad:
                reserva.porcentaje_configurado = configuracion.porcentaje
                reserva.fijar_condiciones_pago()
                reserva.id_abono = PagoAbono.objects.create(
                    valor=reserva.importe_pago_solicitado, fecha=hoy, simulado=True,
                )
            reserva.save()

        RegistrosAuditoria.objects.create(accion=MARCA_DEMO)
        self.stdout.write(self.style.SUCCESS(
            f'Datos ficticios cargados. {len(asignaciones)} profesionales y servicios, '
            f'{len(clientes)} clientes y {len(CITAS)} citas.'
        ))
