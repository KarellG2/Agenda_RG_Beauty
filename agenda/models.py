from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import connection, models
from django.db.models.functions import Lower, NullIf, Replace, Trim
from django.utils import timezone


PORCENTAJE_ABONO_INICIAL = 20


class ConfiguracionAbono(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    porcentaje = models.PositiveSmallIntegerField(
        default=PORCENTAJE_ABONO_INICIAL,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=1, porcentaje__gte=1, porcentaje__lte=100),
                name='configuracion_abono_unica_valida',
            ),
        ]

    @classmethod
    def porcentaje_actual(cls):
        return cls.objects.filter(pk=1).values_list('porcentaje', flat=True).first() or PORCENTAJE_ABONO_INICIAL


class ProgramacionRespaldo(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    activa = models.BooleanField(default=False)
    cada_horas = models.PositiveSmallIntegerField(default=6, validators=[MinValueValidator(1), MaxValueValidator(168)])
    proximo = models.DateTimeField(null=True, blank=True)
    reintentar_desde = models.DateTimeField(null=True, blank=True)
    ejecucion = models.UUIDField(null=True, blank=True)
    iniciada = models.DateTimeField(null=True, blank=True)
    ultima_revision = models.DateTimeField(null=True, blank=True)
    fallo_reciente = models.BooleanField(default=False)


class RespaldoProgramado(models.Model):
    id = models.AutoField(primary_key=True)
    archivo = models.CharField(max_length=160, unique=True)
    fecha = models.DateTimeField()


class DiaAgenda(models.Model):
    fecha = models.DateField(primary_key=True)

    @classmethod
    def bloquear(cls, fecha, *, exclusivo=False):
        cls.objects.get_or_create(pk=fecha)
        if exclusivo or connection.vendor not in {'mysql', 'postgresql'}:
            cls.objects.select_for_update().get(pk=fecha)
            return

        # Las reservas de distintos profesionales pueden guardar en paralelo.
        tabla = connection.ops.quote_name(cls._meta.db_table)
        clausula = 'LOCK IN SHARE MODE' if connection.vendor == 'mysql' else 'FOR SHARE'
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT fecha FROM {tabla} WHERE fecha = %s {clausula}', [fecha])


class BloqueoAgenda(models.Model):
    id = models.AutoField(primary_key=True)
    dia = models.ForeignKey(DiaAgenda, on_delete=models.PROTECT)
    personal = models.ForeignKey('Personal', on_delete=models.CASCADE, null=True, blank=True)
    desde = models.TimeField(null=True, blank=True)
    hasta = models.TimeField(null=True, blank=True)
    motivo = models.CharField(max_length=120, blank=True)

    def __str__(self):
        horario = f'{self.desde:%H:%M} a {self.hasta:%H:%M}' if self.desde else 'todo el día'
        return f'{self.dia_id:%d/%m/%Y} · {horario}'

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(desde__isnull=True, hasta__isnull=True)
                    | models.Q(desde__isnull=False, hasta__isnull=False, desde__lt=models.F('hasta'))
                ),
                name='bloqueo_agenda_intervalo_valido',
            ),
        ]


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

class CodigoClienteSMS(models.Model):
    telefono_hash = models.CharField(max_length=64, primary_key=True)
    referencia = models.UUIDField(null=True)
    codigo_hash = models.CharField(max_length=64, blank=True)
    vence_en = models.DateTimeField(null=True)
    ultimo_envio = models.DateTimeField(null=True, db_index=True)
    ventana = models.DateTimeField()
    envios = models.PositiveSmallIntegerField(default=0)
    intentos = models.PositiveSmallIntegerField(default=0)


class LimiteDiarioSMS(models.Model):
    fecha = models.DateField(primary_key=True)
    envios = models.PositiveIntegerField(default=0)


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


class ConfirmacionProfesional(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, related_name='confirmacion_profesional',
    )
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'confirmacion_profesional'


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


class FotoServicio(models.Model):
    servicio = models.OneToOneField(Servicio, on_delete=models.CASCADE, related_name='foto', primary_key=True)
    imagen = models.BinaryField(max_length=512 * 1024)

    class Meta:
        db_table = 'foto_servicio'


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


class PagoSaldoMercadoPago(models.Model):
    id = models.AutoField(primary_key=True)
    abono = models.OneToOneField(PagoAbono, on_delete=models.CASCADE, related_name='checkout_saldo')
    referencia = models.UUIDField(unique=True)
    preferencia_id = models.CharField(max_length=100)
    enlace = models.URLField(max_length=500)
    vence_en = models.DateTimeField()
    saldo = models.DecimalField(max_digits=10, decimal_places=2)
    importe = models.PositiveBigIntegerField()
    pago_mercado_pago = models.CharField(max_length=32, null=True, blank=True, unique=True)


# TABLA RESERVA

class Reserva(models.Model):

    class ModalidadPago(models.TextChoices):
        ABONO = 'abono', 'Abonar'
        TOTAL = 'total', 'Pagar el total'

    ESTADOS = [
        ('confirmado', 'Confirmado'),
        ('pendiente', 'Pendiente'),
        ('cancelado', 'Cancelado'),
    ]

    id_reserva = models.AutoField(primary_key=True)
    fecha = models.DateField()
    hora = models.TimeField()
    recordatorio_habilitado = models.BooleanField(default=False)
    vence_confirmacion = models.DateTimeField(null=True, blank=True, db_index=True, editable=False)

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
    porcentaje_abono_acordado = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(100)],
    )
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
        indexes = [
            models.Index(fields=['fecha', 'hora'], name='reserva_fecha_hora_idx'),
            models.Index(fields=['id_personal', 'fecha', 'hora'], name='reserva_personal_fecha_idx'),
        ]

    @property
    def precio_cita(self):
        if self.precio_acordado is not None:
            return self.precio_acordado
        return self.id_personal_servicio.precio

    @property
    def porcentaje_abono(self):
        if self.porcentaje_abono_acordado is not None:
            return self.porcentaje_abono_acordado
        if self.id_abono_id or self.precio_acordado is not None or self.enlace_mercado_pago:
            return PORCENTAJE_ABONO_INICIAL
        porcentaje = getattr(self, 'porcentaje_configurado', None)
        return porcentaje if porcentaje is not None else ConfiguracionAbono.porcentaje_actual()

    @property
    def etiqueta_pago(self):
        if self.modalidad_pago == self.ModalidadPago.TOTAL:
            return self.get_modalidad_pago_display()
        return f'Abono del {self.porcentaje_abono} %'

    def fijar_condiciones_pago(self):
        self.porcentaje_abono_acordado = self.porcentaje_abono
        self.precio_acordado = self.precio_cita

    @property
    def importe_abono(self):
        return (self.precio_cita * self.porcentaje_abono / 100).quantize(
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
            and self.precio_acordado is not None
            and self.modalidad_pago == self.ModalidadPago.ABONO
            and (self.id_abono.simulado or self.id_abono.pago_mercado_pago)
            and self.saldo_restante > 0
        )

    @staticmethod
    def limite_para_confirmar(fecha, hora, ahora):
        inicio = timezone.make_aware(datetime.combine(fecha, hora)).astimezone(UTC)
        if fecha == timezone.localdate(ahora):
            return inicio - timedelta(minutes=30)
        return min(ahora.astimezone(UTC) + timedelta(hours=24), inicio)

    @property
    def confirmacion_vencida(self):
        return bool(self.estado == 'pendiente' and not self.id_abono_id and self.vence_confirmacion
                    and self.vence_confirmacion <= timezone.now())

    @classmethod
    def confirmaciones_vencidas(cls):
        return models.Q(estado='pendiente', id_abono__isnull=True, vence_confirmacion__lte=timezone.now())

    @property
    def aviso_confirmacion(self):
        if self.vence_confirmacion and self.estado == 'pendiente' and not self.id_abono_id:
            limite = timezone.localtime(self.vence_confirmacion)
            return f'Confirma la cita con un abono o el pago total antes del {limite:%d/%m/%Y a las %H:%M}. Si vence el plazo, la cita se cancela automáticamente.'
        return ''

    @property
    def estado_cliente(self):
        if self.estado == 'cancelado' or self.confirmacion_vencida:
            return 'Cancelada'
        if not self.id_abono_id:
            return 'Pendiente'
        return 'Confirmada'

    @property
    def gestionable_por_cliente(self):
        ahora = timezone.localtime()
        return self.estado != 'cancelado' and not self.confirmacion_vencida and (self.fecha, self.hora) > (ahora.date(), ahora.time())

    def __str__(self):
        return f"Reserva {self.id_reserva}"


# TABLA NOTIFICACION

class LecturaNotificaciones(models.Model):
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True)
    leidas_hasta = models.DateTimeField()

    class Meta:
        db_table = 'lectura_notificaciones'


class CorreoAgenda(models.Model):
    class Evento(models.TextChoices):
        RESERVA = 'reserva', 'Reserva creada'
        ABONO = 'abono', 'Abono realizado'
        TOTAL = 'pago_total', 'Pago total'
        SALDO = 'pago_saldo', 'Pago del saldo'
        CANCELACION = 'cancelacion', 'Cancelación'
        REAGENDAMIENTO = 'reagendamiento', 'Reagendamiento'
        RECORDATORIO = 'recordatorio', 'Recordatorio'
        RECUPERACION = 'recuperacion', 'Recuperación de contraseña'
        INVITACION = 'invitacion', 'Confirmación de cuenta profesional'
        PRUEBA = 'prueba', 'Correo de prueba'

    class Estado(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        ENVIANDO = 'enviando', 'Enviando'
        ENVIADO = 'enviado', 'Enviado'
        FALLIDO = 'fallido', 'Fallido'
        INCIERTO = 'incierto', 'Por revisar'
        DESCARTADO = 'descartado', 'Descartado'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    clave = models.CharField(max_length=120, unique=True, null=True, blank=True)
    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, null=True, blank=True)
    reserva = models.ForeignKey(Reserva, on_delete=models.SET_NULL, null=True, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    evento = models.CharField(max_length=16, choices=Evento.choices)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    asunto = models.CharField(max_length=150, blank=True)
    mensaje = models.TextField(blank=True)
    destinatario = models.EmailField(blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    proximo_intento = models.DateTimeField(default=timezone.now)
    intentos = models.PositiveSmallIntegerField(default=0)
    ultimo_intento = models.DateTimeField(null=True, blank=True)
    enviado_en = models.DateTimeField(null=True, blank=True, db_index=True)
    detalle_error = models.CharField(max_length=160, blank=True)

    class Meta:
        indexes = [models.Index(fields=['estado', 'proximo_intento'], name='correo_pendientes_idx')]


EVENTOS_CORREO_CITA = tuple(
    (valor, etiqueta) for valor, etiqueta in CorreoAgenda.Evento.choices
    if valor not in (CorreoAgenda.Evento.RECUPERACION, CorreoAgenda.Evento.INVITACION, CorreoAgenda.Evento.PRUEBA)
)


def eventos_correo_predeterminados():
    return [valor for valor, _ in EVENTOS_CORREO_CITA]


class ConfiguracionCorreos(models.Model):
    class Unidad(models.TextChoices):
        MINUTOS = 'minutos', 'Minutos'
        HORAS = 'horas', 'Horas'

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    activa = models.BooleanField(default=True)
    eventos = models.JSONField(default=eventos_correo_predeterminados, blank=True)
    anticipacion_recordatorio = models.PositiveSmallIntegerField(
        default=24, validators=[MinValueValidator(1), MaxValueValidator(720)],
    )
    unidad_recordatorio = models.CharField(max_length=7, choices=Unidad.choices, default=Unidad.HORAS)

    @property
    def intervalo_recordatorio(self):
        if self.unidad_recordatorio == self.Unidad.MINUTOS:
            return timedelta(minutes=self.anticipacion_recordatorio)
        return timedelta(hours=self.anticipacion_recordatorio)

    @classmethod
    def actual(cls):
        return cls.objects.filter(pk=1).first() or cls(anticipacion_recordatorio=settings.CORREOS_RECORDATORIO_HORAS)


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
    reserva_numero = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    responsable = models.CharField(max_length=150, blank=True, default='')
    cliente_responsable = models.ForeignKey(Cliente, on_delete=models.SET_NULL, null=True, blank=True)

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

    def __str__(self):
        return f"Registro {self.id_registro}"
