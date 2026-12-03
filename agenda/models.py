from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower, NullIf, Replace, Trim
from django.utils import timezone


# TABLA CLIENTE

class Cliente(models.Model):
    id_cliente = models.AutoField(primary_key=True)
    nombre_c = models.CharField(max_length=100)
    telefono = models.CharField(max_length=20)
    correo = models.EmailField(max_length=150)
    telefono_identidad = models.GeneratedField(
        expression=NullIf(
            Replace(Replace(Replace('telefono', models.Value(' ')), models.Value('-')), models.Value('+')),
            models.Value(''),
        ),
        output_field=models.CharField(max_length=20),
        max_length=20,
        db_persist=True,
        null=True,
        unique=True,
    )
    correo_identidad = models.GeneratedField(
        expression=NullIf(Lower(Trim('correo')), models.Value('')),
        output_field=models.CharField(max_length=150),
        max_length=150,
        db_persist=True,
        null=True,
        unique=True,
    )
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cliente',
    )

    class Meta:
        db_table = 'cliente'

    def __str__(self):
        return self.nombre_c


# TABLA ROL

class Rol(models.Model):
    id_rol = models.AutoField(primary_key=True)
    nombre_rol = models.CharField(max_length=100)
    descripcion = models.TextField()

    class Meta:
        db_table = 'rol'

    def __str__(self):
        return self.nombre_rol


# TABLA PERSONAL

class Personal(models.Model):
    id_personal = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=100)
    credenciales = models.CharField(max_length=255)
    años_experiencia = models.PositiveIntegerField()

    id_rol = models.ForeignKey(
        Rol,
        on_delete=models.PROTECT,
        db_column='id_rol',
        related_name='personal'
    )
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete = models.SET_NULL,
        null = True,
        blank = True,
        related_name = 'personal'
    )
    
    class Meta:
        db_table = 'personal'

    def __str__(self):
        return self.nombre


# TABLA CATEGORIA_SERVICIO

class CategoriaServicio(models.Model):
    id_categoria = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'categoria_servicio'

    def __str__(self):
        return self.nombre


# TABLA SERVICIO

class Servicio(models.Model):
    id_servicio = models.AutoField(primary_key=True)
    nombre_s = models.CharField(max_length=100)
    descripcion = models.TextField()
    categoria = models.ForeignKey(
        CategoriaServicio,
        on_delete=models.PROTECT,
        db_column='id_categoria',
        related_name='servicios',
        null=True,
        blank=True,
    )

    class Meta:
        db_table = 'servicio'

    def __str__(self):
        return self.nombre_s


# TABLA ETIQUETA

class Etiqueta(models.Model):
    id_etiqueta = models.AutoField(primary_key=True)
    nombre = models.CharField(max_length=50, unique=True)
    color = models.CharField(max_length=20, default='#d9c7cc')

    class Meta:
        db_table = 'etiqueta'

    def __str__(self):
        return self.nombre


# TABLA SERVICIO_PERSONAL

class ServicioPersonal(models.Model):
    id_personal_servicio = models.AutoField(primary_key=True)

    id_personal = models.ForeignKey(
        Personal,
        on_delete=models.PROTECT,
        db_column='id_personal',
        related_name='servicios_asignados'
    )

    id_servicio = models.ForeignKey(
        Servicio,
        on_delete=models.CASCADE,
        db_column='id_servicio',
        related_name='personal_asignado'
    )

    duracion_aproximada = models.PositiveIntegerField()
    precio = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        db_table = 'servicio_personal'

    def __str__(self):
        return (
            f'{self.id_servicio} - {self.id_personal} '
            f'(${self.precio} CLP, {self.duracion_aproximada} min)'
        )


# TABLA PAGO_ABONO

class PagoAbono(models.Model):
    id_abono = models.AutoField(primary_key=True)
    valor = models.DecimalField(max_digits=10, decimal_places=2)
    fecha = models.DateField()
    pago_mercado_pago = models.CharField(max_length=32, null=True, blank=True, unique=True)
    simulado = models.BooleanField(default=False)
    saldo_pagado = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))

    class Meta:
        db_table = 'pago_abono'

    def __str__(self):
        return str(self.valor)


# TABLA RESERVA

class Reserva(models.Model):

    class ModalidadPago(models.TextChoices):
        ABONO = 'abono', 'Abonar el 20 %'
        TOTAL = 'total', 'Pagar el total'

    ESTADOS = [
        ('confirmado', 'Confirmado'),
        ('pendiente', 'Pendiente'),
        ('cancelado', 'Cancelado'),
    ]

    id_reserva = models.AutoField(primary_key=True)
    fecha = models.DateField()
    hora = models.TimeField()

    estado = models.CharField(
        max_length=20,
        choices=ESTADOS,
        default='pendiente'
    )

    id_cliente = models.ForeignKey(
        Cliente,
        on_delete=models.PROTECT,
        db_column='id_cliente',
        related_name='reservas'
    )

    id_personal_servicio = models.ForeignKey(
        ServicioPersonal,
        on_delete=models.PROTECT,
        db_column='id_personal_servicio',
        related_name='reservas'
    )

    id_personal = models.ForeignKey(
        Personal,
        on_delete=models.PROTECT,
        db_column='id_personal',
        related_name='reservas'
    )

    id_abono = models.OneToOneField(
        PagoAbono,
        on_delete=models.SET_NULL,
        db_column='id_abono',
        null=True,
        blank=True,
        related_name='reserva'
    )
    modalidad_pago = models.CharField(max_length=10, choices=ModalidadPago.choices, blank=True)
    precio_acordado = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    referencia_mercado_pago = models.UUIDField(null=True, blank=True, unique=True)
    enlace_mercado_pago = models.URLField(max_length=500, blank=True)
    importe_mercado_pago = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    etiquetas = models.ManyToManyField(
        Etiqueta,
        related_name='reservas',
        blank=True,
    )

    class Meta:
        db_table = 'reserva'

    @property
    def precio_cita(self):
        if self.precio_acordado is not None:
            return self.precio_acordado
        return self.id_personal_servicio.precio

    @property
    def importe_abono(self):
        return (self.precio_cita * Decimal('0.20')).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP,
        )

    @property
    def importe_pago_solicitado(self):
        if self.importe_mercado_pago is not None:
            return self.importe_mercado_pago
        return self.precio_cita if self.modalidad_pago == self.ModalidadPago.TOTAL else self.importe_abono

    @property
    def monto_abono(self):
        if self.id_abono_id:
            return self.id_abono.valor
        return self.importe_abono

    @property
    def saldo_restante(self):
        if self.id_abono_id and self.modalidad_pago == self.ModalidadPago.TOTAL:
            return Decimal('0')
        if self.id_abono_id and self.precio_acordado is None:
            return self.monto_abono * 4
        saldo_pagado = self.id_abono.saldo_pagado if self.id_abono_id else Decimal('0')
        return self.precio_cita - self.monto_abono - saldo_pagado

    @property
    def puede_pagar_saldo(self):
        return (
            self.id_abono_id
            and self.id_abono.simulado
            and self.modalidad_pago == self.ModalidadPago.ABONO
            and self.saldo_restante > 0
        )

    @property
    def estado_cliente(self):
        if self.estado == 'cancelado':
            return 'Cancelada'
        if not self.id_abono_id:
            return 'Pendiente'
        return 'Confirmada'

    @property
    def gestionable_por_cliente(self):
        ahora = timezone.localtime()
        return self.estado != 'cancelado' and (self.fecha, self.hora) > (ahora.date(), ahora.time())

    def __str__(self):
        return f"Reserva {self.id_reserva}"


# TABLA NOTIFICACION

class Notificacion(models.Model):
    id_notificacion = models.AutoField(primary_key=True)

    id_cliente = models.ForeignKey(
        Cliente,
        on_delete=models.CASCADE,
        db_column='id_cliente',
        related_name='notificaciones'
    )

    id_reserva = models.ForeignKey(
        Reserva,
        on_delete=models.CASCADE,
        db_column='id_reserva',
        related_name='notificaciones'
    )

    mensaje = models.TextField()
    fecha = models.DateTimeField()
    tipo = models.CharField(max_length=50)

    class Meta:
        db_table = 'notificacion'

    def __str__(self):
        return f"Notificación {self.id_notificacion}"


# TABLA OFICIO

class Oficio(models.Model):
    id_oficio = models.AutoField(primary_key=True)
    nombre_oficio = models.CharField(max_length=100)
    descripcion = models.TextField()

    class Meta:
        db_table = 'oficio'

    def __str__(self):
        return self.nombre_oficio


# TABLA OFICIO_PERSONAL

class OficioPersonal(models.Model):
    id_oficio_personal = models.AutoField(primary_key=True)

    id_oficio = models.ForeignKey(
        Oficio,
        on_delete=models.CASCADE,
        db_column='id_oficio',
        related_name='personal_oficio'
    )

    id_personal = models.ForeignKey(
        Personal,
        on_delete=models.CASCADE,
        db_column='id_personal',
        related_name='oficios'
    )

    class Meta:
        db_table = 'oficio_personal'

    def __str__(self):
        return f"{self.id_oficio} - {self.id_personal}"


# TABLA REGISTROS_AUDITORIA

class RegistrosAuditoria(models.Model):
    id_registro = models.AutoField(primary_key=True)
    accion = models.TextField(max_length=255)
    fecha = models.DateTimeField(auto_now_add=True)

    id_personal = models.ForeignKey(
        Personal,
        on_delete=models.SET_NULL,
        db_column='id_personal',
        related_name='registros_auditoria',
        null=True,
        blank=True,
    )

    class Meta:
        db_table = 'registros_auditoria'
        managed = False

    def __str__(self):
        return f"Registro {self.id_registro}"
