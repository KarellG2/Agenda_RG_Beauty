import re
from datetime import date, datetime, timedelta
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from .models import *
from .permisos import GRUPO_DUENA, GRUPOS_ACCESO


FORMATO_TELEFONO_CHILENO = '+56 9 XXXX XXXX'


class ConfiguracionAbonoForm(forms.Form):
    porcentaje = forms.IntegerField(
        label='Porcentaje de abono (%)',
        min_value=1,
        max_value=100,
        error_messages={
            'required': 'Ingresa un porcentaje de abono.',
            'invalid': 'Ingresa un porcentaje entero.',
            'min_value': 'El porcentaje debe estar entre 1 y 100.',
            'max_value': 'El porcentaje debe estar entre 1 y 100.',
        },
        widget=forms.NumberInput(attrs={'class': 'admin-field'}),
    )

    def clean_porcentaje(self):
        if '.' in str(self['porcentaje'].data):
            raise ValidationError(self.fields['porcentaje'].error_messages['invalid'], code='invalid')
        return self.cleaned_data['porcentaje']


class ConfiguracionCorreosForm(forms.ModelForm):
    eventos = forms.MultipleChoiceField(
        label='Tipos de notificación', choices=EVENTOS_CORREO_CITA, required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = ConfiguracionCorreos
        fields = ['activa', 'eventos', 'anticipacion_recordatorio', 'unidad_recordatorio']
        labels = {'activa': 'Enviar notificaciones de citas', 'anticipacion_recordatorio': 'Anticipación del recordatorio'}
        widgets = {
            'anticipacion_recordatorio': forms.NumberInput(attrs={'class': 'admin-field', 'min': 1, 'max': 720}),
            'unidad_recordatorio': forms.Select(attrs={'class': 'admin-field', 'aria-label': 'Unidad de anticipación'}),
        }


class CorreoPruebaForm(forms.Form):
    destinatario = forms.EmailField(
        label='Enviar prueba a', widget=forms.EmailInput(attrs={'class': 'admin-field', 'autocomplete': 'email'}),
    )


class ProgramacionRespaldoForm(forms.ModelForm):
    class Meta:
        model = ProgramacionRespaldo
        fields = ['activa', 'cada_horas']
        labels = {'activa': 'Hacer respaldos automáticamente', 'cada_horas': 'Intervalo en horas'}
        widgets = {'cada_horas': forms.NumberInput(attrs={'class': 'admin-field'})}


class BloqueoAgendaForm(forms.Form):
    fecha = forms.DateField(
        label='Fecha',
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'class': 'admin-field'}),
    )
    fecha_fin = forms.DateField(
        label='Fecha de término',
        required=False,
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'class': 'admin-field'}),
    )
    tipo = forms.ChoiceField(
        label='Horario',
        choices=[('dia', 'Todo el día'), ('horas', 'Solo algunas horas')],
        initial='dia',
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )
    desde = forms.TimeField(
        label='Hora de inicio', required=False,
        widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'admin-field'}),
    )
    hasta = forms.TimeField(
        label='Hora de término', required=False,
        widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'class': 'admin-field'}),
    )
    motivo = forms.CharField(
        label='Motivo (opcional)', max_length=120, required=False,
        widget=forms.TextInput(attrs={'class': 'admin-field', 'placeholder': 'Ej. Feriado o mantención'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate().isoformat()
        self.fields['fecha'].widget.attrs['min'] = hoy
        self.fields['fecha_fin'].widget.attrs['min'] = hoy

    def clean_fecha(self):
        fecha = self.cleaned_data['fecha']
        if fecha < timezone.localdate():
            raise ValidationError('Selecciona la fecha de hoy o una posterior.')
        return fecha

    def clean(self):
        datos = super().clean()
        inicio = datos.get('fecha')
        fin = datos.get('fecha_fin') or inicio
        if inicio and fin:
            if fin < inicio:
                self.add_error('fecha_fin', 'La fecha de término debe ser igual o posterior a la de inicio.')
            elif (fin - inicio).days >= 366:
                self.add_error('fecha_fin', 'Puedes bloquear hasta 366 días por vez.')
            elif 'fecha_fin' not in self.errors:
                datos['fecha_fin'] = fin
        if datos.get('tipo') == 'dia':
            datos.update(desde=None, hasta=None)
        elif datos.get('tipo') == 'horas':
            desde, hasta = datos.get('desde'), datos.get('hasta')
            if desde is None and 'desde' not in self.errors:
                self.add_error('desde', 'Ingresa la hora de inicio.')
            if hasta is None and 'hasta' not in self.errors:
                self.add_error('hasta', 'Ingresa la hora de término.')
            if desde is not None and hasta is not None and desde >= hasta:
                self.add_error('hasta', 'La hora de término debe ser posterior a la de inicio.')
        return datos


class FiltrosProfesionalesForm(forms.Form):
    cargo = forms.ModelChoiceField(
        queryset=Rol.objects.order_by('nombre_rol', 'pk'),
        label='Cargo',
        required=False,
        empty_label='Todos los cargos',
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )


class FiltrosServiciosForm(forms.Form):
    categoria = forms.ModelChoiceField(
        queryset=CategoriaServicio.objects.order_by('nombre', 'pk'),
        label='Categoría',
        required=False,
        empty_label='Todas las categorías',
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )
    profesional = forms.ModelChoiceField(
        queryset=Personal.objects.filter(servicios_asignados__isnull=False).distinct().order_by('nombre', 'pk'),
        label='Profesional asignado',
        required=False,
        empty_label='Todos los profesionales',
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )


def normalizar_telefono_chileno(telefono):
    compacto = re.sub(r'[\s-]+', '', telefono)
    if not re.fullmatch(r'\+?569[0-9]{8}', compacto):
        raise ValidationError(f'Ingresa un celular chileno con el formato {FORMATO_TELEFONO_CHILENO}.')
    return '+' + compacto.lstrip('+')


def clientes_por_telefono_chileno(telefono):
    return Cliente.objects.filter(telefono_identidad=telefono[1:])


class TelefonoChilenoInput(forms.TextInput):
    input_type = 'tel'

    def __init__(self, clase):
        super().__init__(attrs={
            'class': clase,
            'autocomplete': 'tel',
            'placeholder': FORMATO_TELEFONO_CHILENO,
        })

    def format_value(self, value):
        valor = super().format_value(value)
        if valor and re.fullmatch(r'\+?569[0-9]{8}', valor):
            return f'+56 9 {valor[-8:-4]} {valor[-4:]}'
        return valor


# disponibiilidad horarios
HORARIOS_DISPONIBLES = [
    ('09:00', '09:00 - 10:00'),
    ('10:00', '10:00 - 11:00'),
    ('11:00', '11:00 - 12:00'),
    ('12:00', '12:00 - 13:00'),
    ('14:00', '14:00 - 15:00'),
    ('15:00', '15:00 - 16:00'),
    ('16:00', '16:00 - 17:00'),
]


def intervalo_bloqueado(hora, duracion, bloqueos):
    inicio = datetime.combine(date.min, hora)
    fin = inicio + duracion
    return any(
        desde is None or (inicio < datetime.combine(date.min, hasta) and datetime.combine(date.min, desde) < fin)
        for desde, hasta in bloqueos
    )


def reserva_se_superpone(servicio, fecha, hora, excluir_reserva=None, reservas_existentes=None):
    inicio_nuevo = datetime.combine(fecha, hora)
    fin_nuevo = inicio_nuevo + timedelta(
        minutes=servicio.duracion_aproximada,
    )
    if reservas_existentes is None:
        reservas_existentes = Reserva.objects.filter(
            id_personal=servicio.id_personal,
            fecha=fecha,
        ).exclude(estado='cancelado').select_related('id_personal_servicio')

    for reserva in reservas_existentes:
        if reserva.confirmacion_vencida or (excluir_reserva and reserva.pk == excluir_reserva.pk):
            continue
        inicio_existente = datetime.combine(fecha, reserva.hora)
        fin_existente = inicio_existente + timedelta(
            minutes=reserva.id_personal_servicio.duracion_aproximada,
        )
        if inicio_nuevo < fin_existente and inicio_existente < fin_nuevo:
            return True
    return False


class ServicioForm(forms.ModelForm):
    foto = forms.FileField(
        label='Foto del servicio', required=False,
        help_text='JPG, PNG o WebP de hasta 5 MB. La foto se mostrará en el catálogo público.',
        widget=forms.FileInput(attrs={'class': 'admin-field', 'accept': 'image/jpeg,image/png,image/webp'}),
    )
    quitar_foto = forms.BooleanField(label='Quitar foto actual', required=False)
    personal = forms.ModelChoiceField(
        queryset=Personal.objects.none(),
        label='Profesional a cargo',
        help_text='Selecciona quién realizará este servicio.',
        error_messages={'required': 'Selecciona al profesional a cargo.'},
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )
    duracion_aproximada = forms.IntegerField(
        min_value=1,
        max_value=480,
        label='Duración aproximada (minutos)',
        help_text='Tiempo que se reservará en la agenda. Máximo 480 minutos (8 horas).',
        error_messages={
            'required': 'Indica la duración aproximada.',
            'min_value': 'La duración debe ser de al menos un minuto.',
            'max_value': 'La duración no puede superar los 480 minutos (8 horas).',
            'invalid': 'Ingresa una duración válida en minutos.',
        },
        widget=forms.NumberInput(attrs={
            'class': 'admin-field',
            'min': 1,
        }),
    )
    precio = forms.DecimalField(
        min_value=0,
        max_digits=10,
        decimal_places=2,
        label='Precio (CLP)',
        help_text='Ingresa el valor del servicio en pesos chilenos.',
        error_messages={
            'required': 'Indica el precio del servicio.',
            'min_value': 'El precio no puede ser negativo.',
            'invalid': 'Ingresa un precio válido.',
        },
        widget=forms.NumberInput(attrs={
            'class': 'admin-field',
            'min': 0,
            'step': '0.01',
        }),
    )

    class Meta:
        model = Servicio
        fields = ['nombre_s', 'descripcion', 'categoria']
        labels = {
            'nombre_s': 'Nombre del servicio',
            'descripcion': 'Descripción',
            'categoria': 'Categoría',
        }
        help_texts = {
            'nombre_s': 'Usa un nombre breve y fácil de reconocer al reservar.',
            'descripcion': 'Describe qué incluye el servicio.',
            'categoria': 'Clasifica el servicio para facilitar su búsqueda.',
        }
        widgets = {
            'nombre_s': forms.TextInput(attrs={'class': 'admin-field'}),
            'descripcion': forms.Textarea(attrs={
                'class': 'admin-field admin-textarea',
                'rows': 4,
            }),
            'categoria': forms.Select(attrs={'class': 'admin-field'}),
        }
        error_messages = {
            'nombre_s': {
                'required': 'Ingresa el nombre del servicio.',
                'max_length': 'El nombre no puede superar los 100 caracteres.',
            },
            'descripcion': {
                'required': 'Ingresa una descripción del servicio.',
            },
        }

    def clean_nombre_s(self):
        nombre = self.cleaned_data['nombre_s'].strip()
        if not nombre:
            raise ValidationError('Ingresa el nombre del servicio.')
        return nombre

    def clean_descripcion(self):
        descripcion = self.cleaned_data['descripcion'].strip()
        if not descripcion:
            raise ValidationError('Ingresa una descripción del servicio.')
        return descripcion

    def clean_foto(self):
        archivo = self.cleaned_data['foto']
        if not archivo:
            return None
        if archivo.size > 5 * 1024 * 1024:
            raise ValidationError('La foto debe pesar como máximo 5 MB.')
        try:
            with Image.open(archivo) as original:
                if original.format not in ('JPEG', 'PNG', 'WEBP'):
                    raise ValidationError('Selecciona una imagen JPG, PNG o WebP.')
                if original.width * original.height > 20_000_000:
                    raise ValidationError('La foto debe tener como máximo 20 megapíxeles.')
                ImageOps.exif_transpose(original, in_place=True)
                original.thumbnail((1200, 1200))
                transparente = original.convert('RGBA')
                fondo = Image.new('RGB', original.size, 'white')
                fondo.paste(transparente, mask=transparente.getchannel('A'))
                salida = BytesIO()
                fondo.save(salida, 'JPEG', quality=80, optimize=True)
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
            raise ValidationError('La imagen está dañada o tiene un formato incompatible.')
        imagen = salida.getvalue()
        if len(imagen) > FotoServicio._meta.get_field('imagen').max_length:
            raise ValidationError('La foto es demasiado grande al procesarla. Prueba con una de menor resolución.')
        return imagen

    def clean(self):
        datos = super().clean()
        if datos.get('foto') and datos.get('quitar_foto'):
            self.add_error('quitar_foto', 'Desmarca esta opción si vas a reemplazar la foto.')
        return datos

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['categoria'].queryset = CategoriaServicio.objects.order_by(
            'nombre'
        )
        self.fields['personal'].queryset = Personal.objects.select_related(
            'id_rol'
        ).order_by('nombre')
        if self.instance.pk:
            asignacion = self.instance.personal_asignado.order_by(
                'id_personal__nombre'
            ).first()
            if asignacion:
                self.initial.update({
                    'personal': asignacion.id_personal_id,
                    'duracion_aproximada': asignacion.duracion_aproximada,
                    'precio': asignacion.precio,
                })

    def save_asignacion(self, servicio):
        ServicioPersonal.objects.update_or_create(
            id_servicio=servicio,
            id_personal=self.cleaned_data['personal'],
            defaults={
                'duracion_aproximada': self.cleaned_data['duracion_aproximada'],
                'precio': self.cleaned_data['precio'],
            },
        )

    def guardar_foto(self, servicio):
        imagen = self.cleaned_data['foto']
        if imagen is not None:
            FotoServicio.objects.update_or_create(servicio=servicio, defaults={'imagen': imagen})
        elif self.cleaned_data['quitar_foto']:
            FotoServicio.objects.filter(servicio=servicio).delete()


class RolForm(forms.ModelForm):
    class Meta:
        model = Rol
        fields = ['nombre_rol', 'descripcion']
        labels = {
            'nombre_rol': 'Nombre del cargo o especialidad',
            'descripcion': 'Descripción',
        }
        widgets = {
            'nombre_rol': forms.TextInput(attrs={'class': 'admin-field'}),
            'descripcion': forms.Textarea(attrs={
                'class': 'admin-field admin-textarea',
                'rows': 4,
            }),
        }
        error_messages = {
            'nombre_rol': {
                'required': 'Ingresa el nombre del cargo o especialidad.',
            },
            'descripcion': {'required': 'Ingresa una descripción.'},
        }

    def clean_nombre_rol(self):
        nombre = self.cleaned_data['nombre_rol'].strip()
        if not nombre:
            raise ValidationError('Ingresa el nombre del cargo o especialidad.')
        if Rol.objects.filter(nombre_rol__iexact=nombre).exists():
            raise ValidationError('Ya existe un cargo o especialidad con ese nombre.')
        return nombre

    def clean_descripcion(self):
        descripcion = self.cleaned_data['descripcion'].strip()
        if not descripcion:
            raise ValidationError('Ingresa una descripción.')
        return descripcion


class PersonalForm(forms.ModelForm):
    correo_acceso = forms.EmailField(
        label='Correo de recuperación',
        required=False,
        max_length=254,
        widget=forms.EmailInput(attrs={'class': 'admin-field', 'autocomplete': 'email'}),
    )
    password = forms.CharField(
        label='Contraseña',
        help_text=(
            'Debe tener al menos 8 caracteres, una mayúscula, '
            'un número y un carácter especial.'
        ),
        widget=forms.PasswordInput(attrs={'class': 'admin-field'}),
    )
    nivel_acceso = forms.ChoiceField(
        required=False,
        label='Permisos en el sistema',
        choices=[('', 'Profesional'), *((grupo, grupo) for grupo in GRUPOS_ACCESO)],
        widget=forms.Select(attrs={'class': 'admin-field'}),
    )

    class Meta:
        model = Personal
        fields = ['nombre', 'credenciales', 'años_experiencia', 'id_rol', 'password']
        labels = {
            'nombre': 'Nombre del profesional',
            'credenciales': 'Credenciales o formación',
            'años_experiencia': 'Años de experiencia',
            'id_rol': 'Cargo o especialidad',
            'password': 'Contraseña',
        }
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'admin-field'}),
            'credenciales': forms.TextInput(attrs={'class': 'admin-field'}),
            'años_experiencia': forms.NumberInput(attrs={
                'class': 'admin-field',
                'min': 0,
            }),
            'id_rol': forms.Select(attrs={'class': 'admin-field'}),
        }
        error_messages = {
            'nombre': {'required': 'Ingresa el nombre del profesional.'},
            'credenciales': {'required': 'Ingresa sus credenciales o formación.'},
            'años_experiencia': {
                'required': 'Ingresa los años de experiencia.',
                'invalid': 'Ingresa una cantidad válida de años.',
                'min_value': 'Los años de experiencia no pueden ser negativos.',
            },
            'id_rol': {'required': 'Selecciona un cargo o especialidad.'},
        }

    def __init__(self,
                 *args,
                 puede_otorgar_accesos=False,
                 puede_asignar_duena=False,
                 **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['id_rol'].queryset = Rol.objects.order_by('nombre_rol')
        if not puede_otorgar_accesos:
            self.fields.pop('nivel_acceso')
        elif not puede_asignar_duena:
            nivel = self.fields['nivel_acceso']
            nivel.choices = [(valor, etiqueta) for valor, etiqueta in nivel.choices if valor != GRUPO_DUENA]

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()
        if not nombre:
            raise ValidationError('Ingresa el nombre del profesional.')
        if get_user_model().objects.filter(username__iexact=nombre).exclude(
            pk=self.instance.usuario_id,
        ).exists():
            raise ValidationError(
                'Ya existe un usuario con ese nombre. Ingresa otro nombre.'
            )
        return nombre

    def clean_credenciales(self):
        credenciales = self.cleaned_data['credenciales'].strip()
        if not credenciales:
            raise ValidationError('Ingresa sus credenciales o formación.')
        return credenciales

    def clean_password(self):
        password = self.cleaned_data['password']
        validate_password(password)
        return password

    def clean_correo_acceso(self):
        return self.cleaned_data['correo_acceso'].strip().lower()


class CategoriaServicioForm(forms.ModelForm):
    class Meta:
        model = CategoriaServicio
        fields = ['nombre', 'descripcion']
        labels = {
            'nombre': 'Nombre de la categoría',
            'descripcion': 'Descripción (opcional)',
        }
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'admin-field'}),
            'descripcion': forms.Textarea(attrs={
                'class': 'admin-field admin-textarea',
                'rows': 4,
            }),
        }
        error_messages = {
            'nombre': {
                'required': 'Ingresa el nombre de la categoría.',
                'max_length': 'El nombre no puede superar los 100 caracteres.',
            },
        }

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()
        if not nombre:
            raise ValidationError('Ingresa el nombre de la categoría.')
        if CategoriaServicio.objects.filter(nombre__iexact=nombre).exists():
            raise ValidationError('Ya existe una categoría con ese nombre.')
        return nombre

    def clean_descripcion(self):
        return self.cleaned_data['descripcion'].strip()


class ReservaForm(forms.ModelForm):
    hora = forms.ChoiceField(
        choices=HORARIOS_DISPONIBLES,
        label='Horario',
        help_text='Solo se mostrarán horarios disponibles para el profesional.',
        error_messages={'required': 'Selecciona un horario para la cita.'},
        widget=forms.Select(attrs={'class': 'form-control'}),
    )
    nombre_cliente = forms.CharField(
        max_length=100,
        label='Ingrese su Nombre',
        help_text='Nombre de la persona que asistirá a la cita.',
        error_messages={'required': 'Ingresa tu nombre.'},
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    telefono_cliente = forms.CharField(
        max_length=20,
        label='Ingrese su Teléfono',
        help_text=f'Formato de celular chileno {FORMATO_TELEFONO_CHILENO}.',
        error_messages={'required': 'Ingresa tu teléfono.'},
        widget=TelefonoChilenoInput('form-control'),
    )
    correo_cliente = forms.EmailField(
        max_length=100,
        label='Ingrese su Correo Electrónico',
        help_text='Ingresa un correo válido para los datos de tu reserva.',
        error_messages={
            'required': 'Ingresa tu correo electrónico.',
            'invalid': 'Ingresa un correo electrónico válido.',
        },
        widget=forms.EmailInput(attrs={'class': 'form-control'}),
    )

    class Meta:
        model = Reserva
        fields = [
            'id_personal_servicio',
            'fecha',
            'hora',
        ]

        labels = {
            'id_personal_servicio': 'Elija un servicio y profesional',
            'fecha': 'Fecha',
        }

        help_texts = {
            'id_personal_servicio': (
                'Cada opción muestra el servicio, el profesional, el precio '
                'y la duración.'
            ),
            'fecha': 'Elige una fecha desde hoy en adelante.',
        }

        widgets = {
            'id_personal_servicio': forms.Select(attrs={
                'class': 'form-control',
            }),
            'fecha': forms.DateInput(
                format='%Y-%m-%d',
                attrs={
                    'type': 'date',
                    'class': 'form-control',
                },
            ),
        }

    def __init__(self, *args, cliente=None, personal_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha'].widget.attrs['min'] = timezone.localdate().isoformat()
        self.fields['id_personal_servicio'].queryset = (
            ServicioPersonal.objects.select_related(
                'id_servicio',
                'id_personal',
            ).order_by('id_servicio__nombre_s', 'id_personal__nombre')
        )
        if personal_id is not None:
            self.fields['id_personal_servicio'].queryset = (
                self.fields['id_personal_servicio'].queryset.filter(id_personal_id=personal_id)
            )
        if cliente:
            for field_name, value in (
                ('nombre_cliente', cliente.nombre_c),
                ('telefono_cliente', cliente.telefono),
                ('correo_cliente', cliente.correo),
            ):
                self.fields[field_name].initial = value
                self.fields[field_name].disabled = True

    def clean(self):
        cleaned_data = super().clean()
        servicio = cleaned_data.get('id_personal_servicio')
        fecha = cleaned_data.get('fecha')
        hora = cleaned_data.get('hora')
        if fecha and fecha < timezone.localdate():
            self.add_error('fecha', 'La fecha de la cita no puede estar en el pasado.')
        if (
            servicio
            and fecha
            and hora
            and reserva_se_superpone(
                servicio,
                fecha,
                datetime.strptime(hora, '%H:%M').time(),
                excluir_reserva=self.instance if self.instance.pk else None,
            )
        ):
            self.add_error(
                'hora',
                'Ese profesional ya tiene una cita en ese horario.',
            )
        return cleaned_data

    def clean_telefono_cliente(self):
        telefono = self.cleaned_data['telefono_cliente']
        if self.fields['telefono_cliente'].disabled:
            return telefono
        return normalizar_telefono_chileno(telefono)


class ReservaClienteForm(ReservaForm):
    profesional = forms.ModelChoiceField(
        queryset=Personal.objects.none(),
        label='Profesional',
        help_text='Elige quién realizará tu servicio.',
        error_messages={
            'required': 'Selecciona un profesional.',
            'invalid_choice': 'Selecciona un profesional válido.',
        },
        widget=forms.Select(attrs={'class': 'form-control'}),
    )

    class Meta(ReservaForm.Meta):
        fields = ['profesional', *ReservaForm.Meta.fields]
        labels = {
            **ReservaForm.Meta.labels,
            'id_personal_servicio': 'Servicio',
        }
        help_texts = {
            **ReservaForm.Meta.help_texts,
            'id_personal_servicio': (
                'Se muestran los servicios que ofrece el profesional seleccionado.'
            ),
        }

    def __init__(self, *args, permitir_cliente_existente=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.permitir_cliente_existente = permitir_cliente_existente
        self.cliente_existente = None
        self.fields['profesional'].queryset = Personal.objects.filter(
            servicios_asignados__isnull=False,
        ).distinct().order_by('nombre')
        self.fields['id_personal_servicio'].error_messages['invalid_choice'] = (
            'Selecciona un servicio ofrecido por el profesional elegido.'
        )

        self.servicios_disponibles = self.fields['id_personal_servicio'].queryset
        profesional_id = self.data.get('profesional', '')
        if len(profesional_id) <= 10 and profesional_id.isascii() and profesional_id.isdecimal():
            self.fields['id_personal_servicio'].queryset = (
                self.servicios_disponibles.filter(id_personal_id=int(profesional_id))
            )

    def clean(self):
        cleaned_data = super().clean()
        profesional = cleaned_data.get('profesional')
        servicio = cleaned_data.get('id_personal_servicio')
        fecha = cleaned_data.get('fecha')
        hora = cleaned_data.get('hora')
        ahora = timezone.localtime()
        if fecha == ahora.date() and hora:
            hora_cita = datetime.strptime(hora, '%H:%M').time()
            if hora_cita <= ahora.time():
                self.add_error('hora', 'Elige una hora futura.')
            elif not self.permitir_cliente_existente and Reserva.limite_para_confirmar(fecha, hora_cita, ahora) <= ahora:
                self.add_error('hora', 'Elige una hora con más de 30 minutos de anticipación.')
        if profesional and servicio and servicio.id_personal_id != profesional.pk:
            self.add_error(
                'id_personal_servicio',
                'Selecciona un servicio ofrecido por el profesional elegido.',
            )
        if not self.fields['telefono_cliente'].disabled:
            telefono = cleaned_data.get('telefono_cliente')
            correo = cleaned_data.get('correo_cliente', '').strip().lower()
            if self.permitir_cliente_existente and telefono and correo:
                self.cliente_existente = clientes_por_telefono_chileno(telefono).filter(correo_identidad=correo).first()
            if self.cliente_existente is None:
                self.marcar_contacto_registrado()
        return cleaned_data

    def marcar_contacto_registrado(self):
        telefono = self.cleaned_data.get('telefono_cliente')
        correo = self.cleaned_data.get('correo_cliente', '').strip().lower()
        telefono_repetido = telefono and clientes_por_telefono_chileno(telefono).exists()
        correo_repetido = correo and Cliente.objects.filter(correo_identidad=correo).exists()
        ayuda = 'Inicia sesión con tu cuenta o contacta a RG Beauty si no tienes acceso.'
        if telefono_repetido:
            self.add_error('telefono_cliente', f'Este teléfono ya está registrado. {ayuda}')
        if correo_repetido:
            self.add_error('correo_cliente', f'Este correo ya está registrado. {ayuda}')
        return telefono_repetido or correo_repetido


class ReservaAdminForm(ReservaForm):
    estado = forms.ChoiceField(
        choices=Reserva.ESTADOS,
        label='Estado de la reserva',
        widget=forms.Select(attrs={'class': 'form-control'}),
    )
    class Meta(ReservaForm.Meta):
        fields = [*ReservaForm.Meta.fields, 'estado']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.estado == 'confirmado' and not self.instance.id_abono_id:
            self.initial['estado'] = 'pendiente'

    def clean_estado(self):
        estado = self.cleaned_data['estado']
        if estado == 'confirmado' and self.instance.enlace_mercado_pago and not self.instance.id_abono_id:
            raise forms.ValidationError('Mercado Pago todavía no ha confirmado el pago.')
        return estado


class ReservaAsistenteForm(ReservaAdminForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial['estado'] = self.instance.estado
        self.fields['estado'].choices = [
            (clave, etiqueta) for clave, etiqueta in Reserva.ESTADOS
            if clave in {self.instance.estado, 'cancelado'}
        ]

    def clean_estado(self):
        return self.cleaned_data['estado']


class ReagendarReservaForm(forms.ModelForm):
    hora = ReservaForm.base_fields['hora']

    class Meta(ReservaForm.Meta):
        fields = ['fecha', 'hora']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['fecha'].widget.attrs['min'] = timezone.localdate().isoformat()
        self.fields['hora'].help_text = 'La disponibilidad se comprueba al guardar.'
        if self.instance.hora:
            self.initial['hora'] = self.instance.hora.strftime('%H:%M')
        if not self.is_bound:
            self.fields['hora'].choices = [
                ('', 'Selecciona una hora'),
                *horarios_para_servicio(self.instance.id_personal_servicio, self.instance.fecha, self.instance),
            ]

    def clean(self):
        datos = super().clean()
        fecha, horario = datos.get('fecha'), datos.get('hora')
        if not fecha or not horario:
            return datos

        hora = datetime.strptime(horario, '%H:%M').time()
        ahora = timezone.localtime()
        if (fecha, hora) <= (ahora.date(), ahora.time()):
            self.add_error('fecha', 'Elige una fecha y hora futuras.')
        elif (self.instance.vence_confirmacion and not self.instance.id_abono_id
              and Reserva.limite_para_confirmar(fecha, hora, ahora) <= ahora):
            self.add_error('hora', 'Elige una hora con más de 30 minutos de anticipación.')
        elif reserva_se_superpone(
            self.instance.id_personal_servicio, fecha, hora, excluir_reserva=self.instance,
        ):
            self.add_error('hora', 'Ese profesional ya tiene una cita en ese horario.')
        return datos


def horarios_para_servicio(servicio, fecha, excluir_reserva=None, *, incluir_horas_pasadas=False,
                           exigir_plazo_confirmacion=False):
    ahora = timezone.localtime()
    if fecha < ahora.date():
        return []
    bloqueos = list(BloqueoAgenda.objects.filter(dia_id=fecha).filter(
        Q(personal__isnull=True) | Q(personal_id=servicio.id_personal_id),
    ).values_list('desde', 'hasta'))
    if any(desde is None for desde, _ in bloqueos):
        return []
    duracion = timedelta(minutes=servicio.duracion_aproximada)
    ocupadas = (
        Reserva.objects.filter(id_personal_id=servicio.id_personal_id, fecha=fecha)
        .exclude(estado='cancelado').select_related('id_personal_servicio')
    )
    if excluir_reserva is not None:
        ocupadas = ocupadas.exclude(pk=excluir_reserva.pk)
    ocupadas = list(ocupadas)
    horarios = []
    for valor, etiqueta in HORARIOS_DISPONIBLES:
        hora = datetime.strptime(valor, '%H:%M').time()
        if (
            (incluir_horas_pasadas or (fecha, hora) > (ahora.date(), ahora.time()))
            and (not exigir_plazo_confirmacion or Reserva.limite_para_confirmar(fecha, hora, ahora) > ahora)
            and not intervalo_bloqueado(hora, duracion, bloqueos)
            and not reserva_se_superpone(servicio, fecha, hora, reservas_existentes=ocupadas)
        ):
            horarios.append((valor, etiqueta))
    return horarios


class AutenticacionForm(forms.Form):
    nombre = forms.CharField(
        max_length=100,
        label='Ingrese su Nombre',
        error_messages={'required': 'Ingresa tu nombre de usuario.'},
    )
    password = forms.CharField(
        widget=forms.PasswordInput(),
        label='Ingrese su Contraseña',
        error_messages={'required': 'Ingresa tu contraseña.'},
    )
    recordar_sesion = forms.BooleanField(label='Mantener mi sesión iniciada', required=False)


class ConfirmarAdminDjangoForm(forms.Form):
    password = forms.CharField(
        label='Tu contraseña', strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': 'Ingresa tu contraseña.'},
    )


class AutenticacionClienteForm(forms.Form):
    telefono = forms.CharField(
        max_length=20,
        label='Celular',
        error_messages={'required': 'Ingresa tu celular.'},
        widget=TelefonoChilenoInput('form-control'),
    )
    recordar_sesion = forms.BooleanField(label='Mantener mi sesión iniciada', required=False)

    def clean_telefono(self):
        return normalizar_telefono_chileno(self.cleaned_data['telefono'])


class CodigoClienteForm(forms.Form):
    codigo = forms.RegexField(
        regex=r'\A[0-9]{6}\Z',
        max_length=6,
        label='Código SMS',
        error_messages={
            'required': 'Ingresa el código SMS.',
            'invalid': 'Ingresa los 6 dígitos del código SMS.',
            'max_length': 'Ingresa los 6 dígitos del código SMS.',
        },
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code',
        }),
    )

class CodigoReservaClienteForm(CodigoClienteForm):
    recordar_sesion = forms.BooleanField(label='Mantener mi sesión iniciada', required=False)


class ClienteUpdateForm(forms.ModelForm):
    class Meta:
        model = Cliente
        fields = ['nombre_c', 'telefono', 'correo']
        labels = {
            'nombre_c': 'Nombre',
            'telefono': 'Celular',
            'correo': 'Correo electrónico',
        }
        widgets = {
            'nombre_c': forms.TextInput(attrs={'class': 'form-control'}),
            'telefono': TelefonoChilenoInput('form-control'),
            'correo': forms.EmailInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, editar_telefono=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not editar_telefono:
            self.fields['telefono'].disabled = True

    def clean_correo(self):
        correo = self.cleaned_data['correo'].strip().lower()
        if Cliente.objects.filter(correo_identidad=correo).exclude(pk=self.instance.pk).exists():
            raise ValidationError('Este correo ya está en uso')
        return correo

    def clean_telefono(self):
        if self.fields['telefono'].disabled:
            return self.instance.telefono
        telefono = normalizar_telefono_chileno(self.cleaned_data['telefono'])
        if clientes_por_telefono_chileno(telefono).exclude(pk=self.instance.pk).exists():
            raise ValidationError('Este teléfono ya está en uso')
        return telefono

    def guardar_contacto(self):
        try:
            with transaction.atomic():
                return self.save()
        except IntegrityError:
            telefono = self.cleaned_data['telefono']
            correo = self.cleaned_data['correo']
            repetido = False
            if clientes_por_telefono_chileno(telefono).exclude(pk=self.instance.pk).exists():
                self.add_error('telefono', 'Este teléfono ya está en uso')
                repetido = True
            if Cliente.objects.filter(correo_identidad=correo).exclude(pk=self.instance.pk).exists():
                self.add_error('correo', 'Este correo ya está en uso')
                repetido = True
            if not repetido:
                raise
            return None

class PersonalUpdateForm(PersonalForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop('password')
        if not self.instance.usuario_id:
            self.fields.pop('correo_acceso')

    class Meta(PersonalForm.Meta):
        fields = ['nombre', 'credenciales', 'años_experiencia', 'id_rol']
