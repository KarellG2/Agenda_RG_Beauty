import base64
import hashlib
import hmac
import json
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from email import policy
from email.parser import BytesParser
from gzip import open as abrir_respaldo
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from . import correos, sms
from .forms import PersonalForm, ReservaClienteForm
from .models import (
    BloqueoAgenda,
    Cliente,
    CategoriaServicio,
    CodigoClienteSMS,
    ConfiguracionCorreos,
    CorreoAgenda,
    ConfiguracionAbono,
    ConfirmacionProfesional,
    DiaAgenda,
    Etiqueta,
    FotoServicio,
    PagoAbono,
    PagoSaldoMercadoPago,
    Personal,
    ProgramacionRespaldo,
    Reserva,
    RespaldoProgramado,
    RegistrosAuditoria,
    Rol,
    Servicio,
    ServicioPersonal,
)
from .validators import PasswordRequirementsValidator
from .permisos import GRUPO_ASISTENTES, GRUPO_DESARROLLADORES, GRUPO_DUENA
from .respaldos import finalizar_respaldo, reservar_ejecucion_respaldo


def crear_usuario_con_grupo(grupo, **datos):
    usuario = get_user_model().objects.create_user(**datos)
    grupo, _ = Group.objects.get_or_create(name=grupo)
    usuario.groups.add(grupo)
    return usuario


class RespaldoTests(TransactionTestCase):
    def setUp(self):
        self.respaldo_url = reverse('descargar_respaldo')
        self.configuracion_url = reverse('configuracion_admin')
        self.admin = get_user_model().objects.create_superuser(
            username='admin-respaldo', password='clave-de-pruebas',
        )

    def test_requiere_superusuario_y_post_con_csrf(self):
        self.assertEqual(self.client.post(self.respaldo_url).status_code, 302)
        staff = get_user_model().objects.create_user(username='personal-respaldo', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(self.respaldo_url).status_code, 403)
        self.assertEqual(self.client.get(self.configuracion_url).status_code, 403)
        self.assertNotContains(self.client.get(reverse('vista_administracion')), 'respaldo-segundo-plano')

        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        configuracion = navegador.get(self.configuracion_url)
        self.assertContains(configuracion, 'Descargar respaldo')
        self.assertContains(configuracion, 'respaldo-temporizador')
        dashboard = navegador.get(reverse('vista_administracion'))
        self.assertContains(dashboard, 'respaldo-segundo-plano')
        self.assertEqual(dashboard.context['clave_sesion_respaldo'], configuracion.context['clave_sesion_respaldo'])
        self.assertNotContains(dashboard, navegador.cookies['sessionid'].value)
        self.assertEqual(navegador.get(self.respaldo_url).status_code, 405)
        self.assertEqual(navegador.post(self.respaldo_url).status_code, 403)

    def test_descarga_restaurable_con_datos_y_permisos(self):
        call_command('cargar_demo', stdout=StringIO())
        dia = DiaAgenda.objects.create(fecha=timezone.localdate())
        BloqueoAgenda.objects.create(dia=dia, motivo='Feriado de prueba')
        grupo = Group.objects.create(name='Agenda respaldo')
        grupo.permissions.add(Permission.objects.get(
            content_type__app_label='agenda', codename='view_reserva',
        ))
        self.admin.groups.add(grupo)
        totales = {
            modelo: modelo.objects.count() for modelo in (
                Cliente, Reserva, PagoAbono, Personal, Servicio, RegistrosAuditoria, BloqueoAgenda,
            )
        }

        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        navegador.get(self.configuracion_url)
        respuesta = navegador.post(self.respaldo_url, {
            'csrfmiddlewaretoken': navegador.cookies['csrftoken'].value,
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/gzip')
        self.assertIn('attachment; filename="rg-beauty-respaldo-', respuesta['Content-Disposition'])
        self.assertIn('no-store', respuesta['Cache-Control'])

        with TemporaryDirectory() as temporal:
            archivo = Path(temporal) / 'respaldo.json.gz'
            with archivo.open('wb') as salida:
                salida.writelines(respuesta.streaming_content)
            respuesta.close()
            call_command('flush', interactive=False, verbosity=0)
            call_command('loaddata', archivo, verbosity=0)

        for modelo, total in totales.items():
            self.assertEqual(modelo.objects.count(), total)
        admin_restaurado = get_user_model().objects.get(username=self.admin.username)
        self.assertTrue(admin_restaurado.is_superuser)
        self.assertTrue(admin_restaurado.check_password('clave-de-pruebas'))
        self.assertTrue(admin_restaurado.groups.get().permissions.filter(codename='view_reserva').exists())
        self.assertEqual(Personal.objects.get(usuario=admin_restaurado).nombre, self.admin.username)

    def test_dueña_y_desarrolladores_pueden_descargar_respaldo(self):
        for grupo in (GRUPO_DUENA, GRUPO_DESARROLLADORES):
            with self.subTest(grupo=grupo):
                usuario = crear_usuario_con_grupo(grupo, username=f'respaldo-{grupo}')
                self.client.force_login(usuario)
                respuesta = self.client.post(self.respaldo_url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta['Content-Type'], 'application/gzip')
                respuesta.close()

    def test_comando_publica_solo_archivos_completos(self):
        with TemporaryDirectory() as temporal:
            carpeta = Path(temporal)
            salida = StringIO()
            call_command('respaldar_datos', carpeta, stdout=salida)
            copia = Path(salida.getvalue().strip())
            self.assertEqual(copia.parent, carpeta.resolve())
            with abrir_respaldo(copia, 'rt', encoding='utf-8') as archivo:
                registros = json.load(archivo)
            self.assertTrue(any(
                fila['model'] == 'auth.user' and fila['fields']['username'] == self.admin.username
                for fila in registros
            ))

            with patch('agenda.management.commands.respaldar_datos.escribir_respaldo', side_effect=OSError):
                with self.assertRaises(CommandError):
                    call_command('respaldar_datos', carpeta, stdout=StringIO())
            self.assertEqual(list(carpeta.iterdir()), [copia])

    def test_programacion_guarda_y_descarga_copias_y_se_puede_pausar(self):
        self.client.force_login(self.admin)
        url = reverse('programar_respaldo')
        with TemporaryDirectory() as carpeta, override_settings(RESPALDOS_ALMACENAMIENTO={
            'BACKEND': 'django.core.files.storage.FileSystemStorage',
            'OPTIONS': {'location': carpeta},
        }):
            self.assertRedirects(self.client.post(url, {'activa': 'on', 'cada_horas': 6}), self.configuracion_url)
            configuracion = self.client.get(self.configuracion_url)
            self.assertNotContains(configuracion, 'Programación en el servidor')
            self.assertNotContains(configuracion, 'Copias automáticas')
            call_command('ejecutar_respaldos_programados', stdout=StringIO())
            copia = RespaldoProgramado.objects.get()
            programa = ProgramacionRespaldo.objects.get()
            self.assertGreater(programa.proximo, timezone.now() + timedelta(hours=5, minutes=59))
            call_command('ejecutar_respaldos_programados', stdout=StringIO())
            self.assertEqual(RespaldoProgramado.objects.count(), 1)

            detalle = reverse('descargar_respaldo_programado', args=[copia.pk])
            respuesta = self.client.get(detalle)
            self.assertEqual(respuesta['Content-Type'], 'application/gzip')
            self.assertIn('no-store', respuesta['Cache-Control'])
            with (Path(carpeta) / copia.archivo).open('rb') as archivo:
                self.assertEqual(b''.join(respuesta.streaming_content), archivo.read())
            respuesta.close()
            with abrir_respaldo(Path(carpeta) / copia.archivo, 'rt', encoding='utf-8') as archivo:
                registros = json.load(archivo)
            self.assertTrue(any(fila['model'] == 'auth.user' for fila in registros))
            self.assertFalse(any(fila['model'] == 'agenda.programacionrespaldo' for fila in registros))

            self.assertRedirects(self.client.post(url, {'cada_horas': 6}), self.configuracion_url)
            call_command('ejecutar_respaldos_programados', stdout=StringIO())
            programa.refresh_from_db()
            self.assertFalse(programa.activa)
            self.assertEqual(RespaldoProgramado.objects.count(), 1)

    def test_solo_superusuarios_pueden_programar_y_descargar_copias(self):
        url = reverse('programar_respaldo')
        self.assertEqual(self.client.post(url, {'activa': 'on', 'cada_horas': 6}).status_code, 302)
        staff = get_user_model().objects.create_user(username='gestion-programacion', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(url, {'activa': 'on', 'cada_horas': 6}).status_code, 403)
        detalle = reverse('descargar_respaldo_programado', args=[1])
        self.assertEqual(self.client.get(detalle).status_code, 403)
        self.assertEqual(self.client.get(self.configuracion_url).status_code, 403)

        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        self.assertEqual(navegador.get(url).status_code, 405)
        self.assertEqual(navegador.post(url, {'activa': 'on', 'cada_horas': 6}).status_code, 403)
        self.assertFalse(ProgramacionRespaldo.objects.exists())

    @override_settings(RESPALDOS_ALMACENAMIENTO=None)
    def test_rechaza_intervalos_invalidos_y_activacion_sin_almacenamiento(self):
        self.client.force_login(self.admin)
        url = reverse('programar_respaldo')
        respuesta = self.client.post(url, {'activa': 'on', 'cada_horas': 0})
        self.assertRedirects(respuesta, self.configuracion_url)
        self.assertContains(
            self.client.post(url, {'activa': 'on', 'cada_horas': 6}, follow=True),
            'Primero conecta el almacenamiento privado de respaldos.',
        )
        self.assertFalse(ProgramacionRespaldo.objects.exists())

    def test_ejecucion_en_curso_e_intento_fallido_se_vuelven_a_revisar(self):
        ahora = timezone.now()
        ProgramacionRespaldo.objects.create(activa=True, proximo=ahora)
        ejecucion = reservar_ejecucion_respaldo(ahora)
        self.assertIsNotNone(ejecucion)
        self.assertIsNone(reservar_ejecucion_respaldo(ahora + timedelta(minutes=1)))
        finalizar_respaldo(ejecucion)
        programa = ProgramacionRespaldo.objects.get()
        self.assertTrue(programa.fallo_reciente)
        self.assertIsNone(reservar_ejecucion_respaldo(programa.reintentar_desde - timedelta(seconds=1)))
        self.assertIsNotNone(reservar_ejecucion_respaldo(programa.reintentar_desde))


class BloqueoAgendaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        usuarios = get_user_model().objects
        cls.admin = crear_usuario_con_grupo(GRUPO_DUENA, username='gestion-bloqueos')
        cliente = Cliente.objects.create(
            nombre_c='Cliente de agenda', telefono='+56912345678', correo='agenda@example.invalid',
            usuario=usuarios.create_user(username='cliente-bloqueos'),
        )
        personal = Personal.objects.create(
            nombre='Profesional de agenda', años_experiencia=1,
            id_rol=Rol.objects.create(nombre_rol='Estilista'),
            usuario=usuarios.create_user(username='profesional-bloqueos'),
        )
        cls.asignacion = ServicioPersonal.objects.create(
            id_servicio=Servicio.objects.create(nombre_s='Corte'), id_personal=personal,
            duracion_aproximada=90, precio=10000,
        )
        cls.fecha = timezone.localdate() + timedelta(days=3)
        cls.reserva = Reserva.objects.create(
            fecha=cls.fecha, hora=time(14), id_cliente=cliente, id_personal=personal,
            id_personal_servicio=cls.asignacion,
        )

    def setUp(self):
        self.configuracion = reverse('configuracion_admin')
        self.editar = reverse('reserva_editar', args=[self.reserva.pk])
        self.agendar = reverse('agendar_cita')
        self.client.force_login(self.admin)
        self.navegador_cliente = Client()
        self.navegador_cliente.force_login(self.reserva.id_cliente.usuario)

    def bloquear(self, fecha, **horario):
        return self.client.post(self.configuracion, {
            'fecha': fecha.isoformat(), 'tipo': 'horas' if horario else 'dia', **horario,
        })

    def horas_visibles(self, navegador, url, fecha):
        respuesta = navegador.get(url, {'horarios': fecha.isoformat(), 'servicio': self.asignacion.pk})
        return dict(respuesta.json()['horarios'])

    def test_cierre_y_reapertura_del_dia_conserva_la_reserva_existente(self):
        self.assertRedirects(self.bloquear(self.fecha), self.configuracion)
        self.assertRedirects(self.bloquear(self.fecha), self.configuracion)
        bloqueo = BloqueoAgenda.objects.get()
        self.assertContains(self.client.get(self.configuracion), 'Todo el día')
        agenda = reverse('agendar_cita_admin')
        self.assertContains(self.client.get(agenda, {'fecha': self.fecha}), 'Día bloqueado')
        self.assertContains(self.client.get(agenda, {'fecha': self.fecha, 'vista': 'semanal'}), 'Día bloqueado')
        self.assertEqual(self.horas_visibles(self.navegador_cliente, self.agendar, self.fecha), {})
        self.assertEqual(set(self.horas_visibles(self.client, self.editar, self.fecha)), {'14:00'})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'pendiente')

        quitar = reverse('quitar_bloqueo_agenda', args=[bloqueo.pk])
        self.assertEqual(self.navegador_cliente.post(quitar).status_code, 403)
        self.assertEqual(self.client.get(quitar).status_code, 405)
        self.assertRedirects(self.client.post(quitar), self.configuracion)
        self.assertIn('09:00', self.horas_visibles(self.navegador_cliente, self.agendar, self.fecha))
        self.assertEqual(RegistrosAuditoria.objects.filter(accion__contains='bloque').count(), 2)

    def test_franja_horaria_impide_guardar_citas_y_detecta_traslapes(self):
        fecha = self.fecha + timedelta(days=1)
        self.assertRedirects(self.bloquear(fecha, desde='10:30', hasta='11:00'), self.configuracion)
        horas = self.horas_visibles(self.navegador_cliente, self.agendar, fecha)
        self.assertIn('09:00', horas)
        self.assertNotIn('10:00', horas)
        self.assertIn('11:00', horas)
        self.assertNotIn('10:00', self.horas_visibles(self.navegador_cliente, self.editar, fecha))
        self.assertNotIn('10:00', self.horas_visibles(self.client, self.editar, fecha))
        self.assertContains(self.client.get(reverse('agendar_cita_admin'), {'fecha': fecha}), '10:00 · Bloqueado')

        datos = {
            'profesional': self.asignacion.id_personal_id, 'id_personal_servicio': self.asignacion.pk,
            'fecha': fecha.isoformat(), 'hora': '10:00', 'estado': 'pendiente',
        }
        for navegador, ruta in (
            (self.navegador_cliente, self.agendar), (self.navegador_cliente, self.editar), (self.client, self.editar),
        ):
            self.assertContains(navegador.post(ruta, datos), 'La agenda está bloqueada para ese horario.')
        self.assertEqual(Reserva.objects.count(), 1)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.fecha, self.fecha)
        self.assertRedirects(
            self.navegador_cliente.post(self.editar, {**datos, 'hora': '11:00'}), reverse('ver_citas_cliente'),
        )

    def test_formulario_rechaza_fechas_pasadas_e_intervalos_invalidos(self):
        self.assertContains(self.bloquear(self.fecha, desde='11:00', hasta='10:00'), 'debe ser posterior')
        self.assertContains(self.bloquear(self.fecha, desde='10:00'), 'Ingresa la hora de término.')
        ayer = timezone.localdate() - timedelta(days=1)
        self.assertContains(self.bloquear(ayer), 'Selecciona la fecha de hoy o una posterior.')
        self.assertEqual(BloqueoAgenda.objects.count(), 0)
        self.assertEqual(self.navegador_cliente.post(self.configuracion, {'fecha': self.fecha, 'tipo': 'dia'}).status_code, 403)
        profesional = Client()
        profesional.force_login(self.asignacion.id_personal.usuario)
        self.assertEqual(profesional.get(self.configuracion).status_code, 403)

    def test_bloqueo_por_rango_incluye_ambos_extremos_y_conserva_las_citas(self):
        inicio = self.fecha
        fin = inicio + timedelta(days=7)
        datos = {'fecha': inicio.isoformat(), 'fecha_fin': fin.isoformat(), 'tipo': 'dia'}
        self.assertContains(self.client.get(self.configuracion), 'Bloquear varios días')
        self.assertRedirects(self.client.post(self.configuracion, datos), self.configuracion)
        self.assertRedirects(self.client.post(self.configuracion, datos), self.configuracion)
        self.assertEqual(
            list(BloqueoAgenda.objects.order_by('dia_id').values_list('dia_id', flat=True)),
            [inicio + timedelta(days=offset) for offset in range(8)],
        )
        for dia in (inicio, inicio + timedelta(days=3), fin):
            self.assertEqual(self.horas_visibles(self.navegador_cliente, self.agendar, dia), {})
        self.assertIn('09:00', self.horas_visibles(self.navegador_cliente, self.agendar, fin + timedelta(days=1)))
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'pendiente')
        self.assertEqual(RegistrosAuditoria.objects.filter(accion__contains='Se bloqueó la agenda').count(), 1)

    def test_rechaza_rango_invertido_sin_guardar_bloqueos(self):
        self.assertContains(self.client.post(self.configuracion, {
            'fecha': self.fecha.isoformat(),
            'fecha_fin': (self.fecha - timedelta(days=1)).isoformat(),
            'tipo': 'dia',
        }), 'La fecha de término debe ser igual o posterior')
        self.assertFalse(BloqueoAgenda.objects.exists())


class ServicioAdminTests(TestCase):
    def setUp(self):
        self.admin = crear_usuario_con_grupo(
            GRUPO_DESARROLLADORES,
            username='administradora',
            password='test-password',
        )
        self.client.force_login(self.admin)
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        self.personal = Personal.objects.create(
            nombre='Profesional a cargo',
            credenciales='',
            años_experiencia=3,
            id_rol=rol,
        )

    def test_crear_superusuario_crea_personal_asociado(self):
        superusuario = get_user_model().objects.create_superuser(
            username='superadministrador',
            email='admin@example.com',
            password='test-password',
        )

        personal = Personal.objects.get(usuario=superusuario)
        self.assertEqual(personal.nombre, 'superadministrador')
        self.assertEqual(personal.id_rol.nombre_rol, 'Superadministrador')
        self.assertEqual(personal.credenciales, 'Superusuario')
        self.assertEqual(personal.años_experiencia, 0)

    def test_crear_servicio(self):
        categoria = CategoriaServicio.objects.create(nombre='Cuidado de uñas')
        response = self.client.post(reverse('servicio_crear'), {
            'nombre_s': 'Manicure',
            'descripcion': 'Cuidado de uñas',
            'categoria': categoria.pk,
            'personal': self.personal.pk,
            'duracion_aproximada': 45,
            'precio': '18000',
        })

        self.assertRedirects(response, reverse('servicios_admin'))
        servicio = Servicio.objects.get(nombre_s='Manicure')
        self.assertEqual(servicio.categoria, categoria)
        asignacion = ServicioPersonal.objects.get(id_servicio=servicio)
        self.assertEqual(asignacion.id_personal, self.personal)
        self.assertEqual(asignacion.duracion_aproximada, 45)
        self.assertEqual(asignacion.precio, 18000)

    def test_crear_y_editar_servicio_rechaza_duraciones_mayores_al_limite(self):
        datos = {
            'nombre_s': 'Manicure',
            'descripcion': 'Servicio de prueba',
            'categoria': CategoriaServicio.objects.create(nombre='Cuidado de uñas').pk,
            'personal': self.personal.pk,
            'precio': '18000',
        }
        crear = reverse('servicio_crear')
        mensaje = 'La duración no puede superar los 480 minutos (8 horas).'
        respuesta = self.client.post(crear, {**datos, 'duracion_aproximada': 3423})
        self.assertContains(respuesta, mensaje)
        self.assertFalse(Servicio.objects.filter(nombre_s=datos['nombre_s']).exists())
        self.assertRedirects(
            self.client.post(crear, {**datos, 'duracion_aproximada': 480}),
            reverse('servicios_admin'),
        )
        asignacion = ServicioPersonal.objects.get(id_servicio__nombre_s=datos['nombre_s'])
        editar = reverse('servicio_editar', args=[asignacion.id_servicio_id])
        respuesta = self.client.post(editar, {**datos, 'duracion_aproximada': 481})
        self.assertContains(respuesta, mensaje)
        asignacion.refresh_from_db()
        self.assertEqual(asignacion.duracion_aproximada, 480)

    def test_fotos_de_servicios_se_publican_en_catalogo(self):
        datos = {
            'nombre_s': 'Manicure', 'descripcion': 'Cuidado de uñas',
            'personal': self.personal.pk, 'duracion_aproximada': 45, 'precio': '18000',
        }
        for nombre, color in [('Manicure', 'pink'), ('Masaje', 'tan')]:
            self.assertRedirects(
                self.client.post(reverse('servicio_crear'), {
                    **datos, 'nombre_s': nombre, 'foto': self._foto_servicio(color),
                }),
                reverse('servicios_admin'),
            )

        servicio = Servicio.objects.get(nombre_s='Manicure')
        url_foto = reverse('servicio_foto', args=[servicio.pk])
        url_catalogo = reverse('home')
        visitante = Client()
        self.assertContains(visitante.get(url_catalogo), url_foto)
        portada = self.client.get(reverse('vista_administracion'))
        self.assertNotContains(portada, 'Fotos de servicios')
        self.assertNotContains(portada, url_foto)
        imagen = visitante.get(url_foto)
        self.assertEqual(imagen.headers['Content-Type'], 'image/jpeg')
        with Image.open(BytesIO(imagen.content)) as jpeg:
            self.assertEqual(jpeg.size, (1200, 600))
        self.assertEqual(len(jpeg.getexif()), 0)

        editar = reverse('servicio_editar', args=[servicio.pk])
        self.client.post(editar, datos)
        self.assertEqual(visitante.get(url_foto).content, imagen.content)
        self.assertRedirects(
            self.client.post(editar, {**datos, 'foto': self._foto_servicio('gray')}), reverse('servicios_admin'),
        )
        self.assertNotEqual(visitante.get(url_foto).content, imagen.content)
        self.assertRedirects(
            self.client.post(editar, {**datos, 'quitar_foto': 'on'}), reverse('servicios_admin'),
        )
        self.assertEqual(visitante.get(url_foto).status_code, 404)
        self.assertNotContains(visitante.get(url_catalogo), url_foto)

    def test_foto_exige_permisos_y_valida_el_formato_real(self):
        datos = {
            'nombre_s': 'Manicure', 'descripcion': 'Cuidado de uñas',
            'personal': self.personal.pk, 'duracion_aproximada': 45, 'precio': '18000',
        }
        crear = reverse('servicio_crear')
        respuesta = self.client.post(crear, {
            **datos, 'foto': SimpleUploadedFile('foto.png', b'<svg/>', content_type='image/png'),
        })
        self.assertContains(respuesta, 'La imagen está dañada')
        self.assertFalse(Servicio.objects.filter(nombre_s='Manicure').exists())

        asistente = crear_usuario_con_grupo(GRUPO_ASISTENTES, username='asistente-fotos', password='test-password')
        self.client.force_login(asistente)
        self.assertEqual(self.client.post(crear, {**datos, 'foto': self._foto_servicio('pink')}).status_code, 403)
        self.assertFalse(FotoServicio.objects.exists())

    @staticmethod
    def _foto_servicio(color):
        contenido = BytesIO()
        with Image.new('RGB', (1600, 800), color) as foto:
            exif = foto.getexif()
            exif[0x010E] = 'Metadatos de prueba'
            foto.save(contenido, 'PNG', exif=exif)
        return SimpleUploadedFile('servicio.png', contenido.getvalue(), content_type='image/png')

    def test_formulario_creacion_muestra_campos_y_es_espanol(self):
        response = self.client.get(reverse('servicio_crear'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Nombre del servicio')
        self.assertContains(response, 'Descripción')
        self.assertContains(response, 'Categoría')
        self.assertContains(response, 'Profesional a cargo')
        self.assertContains(response, 'Duración aproximada (minutos)')
        self.assertContains(response, 'Precio (CLP)')
        self.assertContains(response, 'Usa un nombre breve y fácil de reconocer al reservar.')
        self.assertContains(response, 'Selecciona quién realizará este servicio.')
        self.assertContains(response, '¿No encuentras la categoría? Crear una nueva')
        self.assertContains(response, '¿No aparece el profesional? Crear uno nuevo')

    def test_boton_agregar_servicio(self):
        response = self.client.get(reverse('servicios_admin'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("servicio_crear")}"',
        )

    def test_crear_profesional_guarda_datos_y_lo_hace_asignable(self):
        response = self.client.post(reverse('profesional_crear'), {
            'nombre': 'Nueva profesional',
            'credenciales': 'Técnica en uñas',
            'años_experiencia': 4,
            'id_rol': self.personal.id_rol_id,
            'password': 'Profesional!23',
        })

        self.assertRedirects(response, reverse('servicio_crear'))
        profesional = Personal.objects.get(nombre='Nueva profesional')
        self.assertEqual(profesional.credenciales, 'Técnica en uñas')
        self.assertEqual(profesional.años_experiencia, 4)
        self.assertIsNotNone(profesional.usuario)
        self.assertTrue(
            profesional.usuario.check_password('Profesional!23')
        )
        self.client.logout()
        login_response = self.client.post(reverse('login'), {
            'nombre': 'Nueva profesional',
            'password': 'Profesional!23',
        })
        self.assertRedirects(login_response, reverse('agendar_cita_admin'))
        self.client.force_login(self.admin)
        self.client.post(reverse('rol_crear'), {
            'nombre_rol': 'Rol auditado',
            'descripcion': 'Acción registrada.',
        })
        self.assertTrue(
            RegistrosAuditoria.objects.filter(
                accion='Se creó el rol "Rol auditado". · Usuario: administradora',
                id_personal=None,
            ).exists()
        )
        formulario_servicio = self.client.get(reverse('servicio_crear'))
        self.assertContains(formulario_servicio, 'Nueva profesional')

    def test_profesional_se_puede_editar_sin_cambiar_la_clave_y_eliminar_su_acceso(self):
        usuario = get_user_model().objects.create_user(username=self.personal.nombre, password='Clave!1234')
        self.personal.usuario = usuario
        self.personal.save(update_fields=['usuario'])
        editar = reverse('profesionales_editar', args=[self.personal.pk])
        datos = {
            'nombre': self.personal.nombre,
            'credenciales': 'Formación actualizada',
            'años_experiencia': 4,
            'id_rol': self.personal.id_rol_id,
        }
        self.assertNotContains(self.client.get(editar), 'type="password"')
        self.assertRedirects(self.client.post(editar, datos), reverse('profesionales_admin'))
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.credenciales, datos['credenciales'])
        self.assertRedirects(
            self.client.post(editar, {**datos, 'nombre': 'Profesional actualizado'}),
            reverse('profesionales_admin'),
        )
        usuario.refresh_from_db()
        self.assertEqual(usuario.username, 'Profesional actualizado')
        self.assertTrue(usuario.check_password('Clave!1234'))
        auditoria = self.client.get(reverse('auditoria_admin'))
        self.assertContains(auditoria, 'Se actualizó el profesional &quot;Profesional actualizado&quot;.')

        self.assertRedirects(
            self.client.post(reverse('profesionales_eliminar', args=[self.personal.pk])),
            reverse('profesionales_admin'),
        )
        self.assertFalse(get_user_model().objects.filter(pk=usuario.pk).exists())
        self.assertContains(self.client.get(reverse('auditoria_admin')), 'Se eliminó el profesional')

    def test_administrador_no_puede_editar_ni_eliminar_al_superusuario(self):
        superior = get_user_model().objects.create_superuser(username='supervisor')
        for ruta in ('profesionales_editar', 'profesionales_eliminar'):
            with self.subTest(ruta=ruta):
                response = self.client.post(reverse(ruta, args=[superior.personal.pk]))
                self.assertEqual(response.status_code, 403)

    def test_auditoria_permite_consultar_registros_anteriores(self):
        for indice in range(11):
            RegistrosAuditoria.objects.create(accion=f'Acción de prueba {indice:02}', id_personal=self.personal)
        auditoria = reverse('auditoria_admin')
        primera = self.client.get(auditoria)
        self.assertContains(primera, 'Acción de prueba 10')
        self.assertNotContains(primera, 'Acción de prueba 00')
        self.assertContains(primera, 'href="?page=2"')
        segunda = self.client.get(auditoria, {'page': 2})
        self.assertContains(segunda, 'Acción de prueba 00')
        self.assertContains(segunda, 'href="?page=1"')
        self.client.logout()
        self.assertRedirects(self.client.get(auditoria), f'{reverse("login")}?next={auditoria}')

    def test_auditoria_clasifica_registros_y_conserva_el_filtro_al_paginar(self):
        url = reverse('auditoria_admin')
        RegistrosAuditoria.objects.create(accion='Se cambió el abono del 20 % al 30 %. · Usuario: administradora')
        RegistrosAuditoria.objects.bulk_create([
            RegistrosAuditoria(accion=f'Se actualizó la reserva #{numero}.', id_personal=self.personal)
            for numero in range(10)
        ])
        RegistrosAuditoria.objects.bulk_create([
            RegistrosAuditoria(accion='Se creó un servicio.', id_personal=self.personal),
            RegistrosAuditoria(accion='Se eliminó un servicio.', id_personal=self.personal),
            RegistrosAuditoria(accion='Acción histórica', id_personal=self.personal),
        ])

        for tipo, etiqueta in (('creacion', 'Creación'), ('eliminacion', 'Eliminación')):
            with self.subTest(tipo=tipo):
                respuesta = self.client.get(url, {'tipo': tipo})
                self.assertContains(respuesta, '<th scope="col">Responsable</th>', html=True)
                self.assertEqual([fila['tipo'] for fila in respuesta.context['filas_auditoria']], [etiqueta])

        primera = self.client.get(url, {'tipo': 'modificacion'})
        self.assertEqual(len(primera.context['filas_auditoria']), 10)
        self.assertContains(primera, 'href="?tipo=modificacion&amp;page=2"')

        segunda = self.client.get(url, {'tipo': 'modificacion', 'page': 2})
        fila, = segunda.context['filas_auditoria']
        self.assertEqual(fila['tipo'], 'Modificación')
        self.assertEqual(fila['detalle'], 'Se cambió el abono del 20 % al 30 %.')
        self.assertEqual(fila['responsable'], 'administradora')
        self.assertContains(self.client.get(url), 'Otra acción')

    def test_crear_rol_permite_luego_crear_profesional_con_ese_rol(self):
        response_rol = self.client.post(reverse('rol_crear'), {
            'nombre_rol': 'Cosmetóloga',
            'descripcion': 'Especialista en tratamientos faciales.',
        })

        self.assertRedirects(response_rol, reverse('profesional_crear'))
        rol = Rol.objects.get(nombre_rol='Cosmetóloga')
        response_profesional = self.client.post(reverse('profesional_crear'), {
            'nombre': 'Ana Profesional',
            'credenciales': 'Certificación en cosmetología',
            'años_experiencia': 2,
            'id_rol': rol.pk,
            'password': 'Cosmetologa!23',
        })

        self.assertRedirects(response_profesional, reverse('servicio_crear'))
        self.assertEqual(
            Personal.objects.get(nombre='Ana Profesional').id_rol,
            rol,
        )

    def test_no_crear_profesional_sin_campos_requeridos(self):
        response = self.client.post(reverse('profesional_crear'), {
            'nombre': '',
            'credenciales': '',
            'años_experiencia': '',
            'id_rol': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ingresa el nombre del profesional.')
        self.assertContains(response, 'Selecciona un cargo o especialidad.')
        self.assertFalse(Personal.objects.filter(nombre='').exists())

    def test_lista_de_profesionales_es_visible_en_administracion(self):
        response = self.client.get(reverse('profesionales_admin'))

        self.assertContains(response, 'Profesionales')
        self.assertContains(response, 'Profesional a cargo')
        self.assertContains(response, 'Crear profesional')
        self.assertContains(
            response,
            f'href="{reverse("profesionales_editar", args=[self.personal.pk])}"',
        )

    def test_buscar_profesionales_por_nombre_o_cargo(self):
        especialidad = Rol.objects.create(nombre_rol='Colorista')
        otro = Personal.objects.create(nombre='Bárbara Vega', id_rol=especialidad, años_experiencia=2)
        url = reverse('profesionales_admin')

        for busqueda, esperado in (
            ('  a cargo  ', self.personal),
            ('COLORISTA', otro),
        ):
            with self.subTest(busqueda=busqueda):
                respuesta = self.client.get(url, {'q': busqueda})
                self.assertEqual(list(respuesta.context['profesionales']), [esperado])
                self.assertContains(respuesta, 'Limpiar')

        respuesta = self.client.get(url, {'q': 'sin coincidencias'})
        self.assertContains(respuesta, 'No hay profesionales que coincidan con la búsqueda.')

        respuesta = self.client.get(url, {'cargo': especialidad.pk, 'q': 'vega'})
        self.assertEqual(list(respuesta.context['profesionales']), [otro])
        self.assertContains(respuesta, f'<option value="{especialidad.pk}" selected>Colorista</option>', html=True)

        respuesta = self.client.get(url, {'cargo': especialidad.pk, 'q': 'a cargo'})
        self.assertEqual(list(respuesta.context['profesionales']), [])

        respuesta = self.client.get(url, {'cargo': 'no-valido'})
        self.assertTrue(respuesta.context['filtros'].has_error('cargo'))
        self.assertEqual(list(respuesta.context['profesionales']), [])

    def test_eliminar_profesional_pide_confirmacion(self):
        response = self.client.get(
            reverse('profesionales_eliminar', args=[self.personal.pk]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '¿Deseas eliminar este profesional?')
        self.assertTrue(Personal.objects.filter(pk=self.personal.pk).exists())

    def test_eliminar_profesional_ocurre_al_confirmar(self):
        response = self.client.post(
            reverse('profesionales_eliminar', args=[self.personal.pk]),
        )

        self.assertRedirects(response, reverse('profesionales_admin'))
        self.assertFalse(Personal.objects.filter(pk=self.personal.pk).exists())

    def test_eliminar_profesional_sin_reservas_elimina_asignaciones(self):
        servicio = Servicio.objects.create(
            nombre_s='Servicio asignado',
            descripcion='Servicio de prueba',
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=self.personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=18000,
        )

        response = self.client.post(
            reverse('profesionales_eliminar', args=[self.personal.pk]),
        )

        self.assertRedirects(response, reverse('profesionales_admin'))
        self.assertFalse(Personal.objects.filter(pk=self.personal.pk).exists())
        self.assertFalse(
            ServicioPersonal.objects.filter(pk=asignacion.pk).exists()
        )
        self.assertTrue(Servicio.objects.filter(pk=servicio.pk).exists())

    def test_eliminar_profesional_con_auditoria_conserva_el_historial(self):
        registro = RegistrosAuditoria.objects.create(
            accion='Acción histórica',
            id_personal=self.personal,
        )

        response = self.client.post(
            reverse('profesionales_eliminar', args=[self.personal.pk]),
        )

        self.assertRedirects(response, reverse('profesionales_admin'))
        self.assertFalse(Personal.objects.filter(pk=self.personal.pk).exists())
        registro.refresh_from_db()
        self.assertIsNone(registro.id_personal)

    def test_crear_servicio_sin_asignacion_no_lo_guarda(self):
        response = self.client.post(reverse('servicio_crear'), {
            'nombre_s': 'Manicure',
            'descripcion': 'Cuidado de uñas',
            'categoria': '',
            'personal': '',
            'duracion_aproximada': '',
            'precio': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Selecciona al profesional a cargo.')
        self.assertFalse(Servicio.objects.exists())

    def test_crear_categoria_guarda_nombre_y_descripcion(self):
        response = self.client.post(reverse('categoria_servicio_crear'), {
            'nombre': 'Cuidado facial',
            'descripcion': 'Tratamientos para el rostro.',
        })

        self.assertRedirects(response, reverse('servicio_crear'))
        categoria = CategoriaServicio.objects.get(nombre='Cuidado facial')
        self.assertEqual(categoria.descripcion, 'Tratamientos para el rostro.')
        formulario_servicio = self.client.get(reverse('servicio_crear'))
        self.assertContains(formulario_servicio, 'Cuidado facial')

    def test_descripcion_de_categoria_es_opcional(self):
        response = self.client.post(reverse('categoria_servicio_crear'), {
            'nombre': 'Masajes',
            'descripcion': '',
        })

        self.assertRedirects(response, reverse('servicio_crear'))
        self.assertEqual(CategoriaServicio.objects.get().descripcion, '')

    def test_no_crear_categoria_sin_nombre_o_con_nombre_duplicado(self):
        CategoriaServicio.objects.create(nombre='Cuidado facial')

        response_vacia = self.client.post(reverse('categoria_servicio_crear'), {
            'nombre': ' ',
            'descripcion': '',
        })
        response_duplicada = self.client.post(reverse('categoria_servicio_crear'), {
            'nombre': 'CUIDADO FACIAL',
            'descripcion': '',
        })

        self.assertEqual(response_vacia.status_code, 200)
        self.assertContains(response_vacia, 'Ingresa el nombre de la categoría.')
        self.assertEqual(response_duplicada.status_code, 200)
        self.assertContains(response_duplicada, 'Ya existe una categoría con ese nombre.')
        self.assertEqual(CategoriaServicio.objects.count(), 1)

    def test_no_crear_servicio_sin_nombre_o_descripcion(self):
        response = self.client.post(reverse('servicio_crear'), {
            'nombre_s': '   ',
            'descripcion': '',
            'categoria': '',
            'personal': self.personal.pk,
            'duracion_aproximada': 45,
            'precio': '18000',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ingresa el nombre del servicio.')
        self.assertContains(response, 'Ingresa una descripción del servicio.')
        self.assertFalse(Servicio.objects.exists())

    def test_editar_servicio(self):
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Descripción inicial',
        )

        response = self.client.post(reverse('servicio_editar', args=[servicio.pk]), {
            'nombre_s': 'Manicure permanente',
            'descripcion': 'Descripción actualizada',
            'categoria': '',
            'personal': self.personal.pk,
            'duracion_aproximada': 50,
            'precio': '20000',
        })

        self.assertRedirects(response, reverse('servicios_admin'))
        servicio.refresh_from_db()
        self.assertEqual(servicio.nombre_s, 'Manicure permanente')
        self.assertEqual(servicio.descripcion, 'Descripción actualizada')
        asignacion = ServicioPersonal.objects.get(id_servicio=servicio)
        self.assertEqual(asignacion.duracion_aproximada, 50)
        self.assertEqual(asignacion.precio, 20000)

    def test_editar_servicio_asigna_categoria(self):
        categoria = CategoriaServicio.objects.create(nombre='Uñas')
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )

        response = self.client.post(
            reverse('servicio_editar', args=[servicio.pk]),
            {
                'nombre_s': 'Manicure',
                'descripcion': 'Cuidado de uñas',
                'categoria': categoria.pk,
                'personal': self.personal.pk,
                'duracion_aproximada': 45,
                'precio': '18000',
            },
        )

        self.assertRedirects(response, reverse('servicios_admin'))
        servicio.refresh_from_db()
        self.assertEqual(servicio.categoria, categoria)

    def test_seccion_de_etiquetas_no_esta_disponible_en_administracion(self):
        response = self.client.get(reverse('servicios_admin'))

        self.assertNotContains(response, 'Etiquetas')
        self.assertEqual(self.client.get('/etiquetas_admin/').status_code, 404)

    def test_eliminar_servicio_sin_asignaciones(self):
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )

        response = self.client.post(reverse('servicio_eliminar', args=[servicio.pk]))

        self.assertRedirects(response, reverse('servicios_admin'))
        self.assertFalse(Servicio.objects.filter(pk=servicio.pk).exists())

    def test_eliminar_servicio_elimina_asignacion_profesional(self):
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        personal = Personal.objects.create(
            nombre='Profesional',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )
        ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=18000,
        )

        response = self.client.post(
            reverse('servicio_eliminar', args=[servicio.pk]),
            follow=True,
        )

        self.assertRedirects(response, reverse('servicios_admin'))
        self.assertFalse(Servicio.objects.filter(pk=servicio.pk).exists())
        self.assertFalse(ServicioPersonal.objects.filter(id_servicio=servicio).exists())

    def test_no_eliminar_servicio_con_reservas(self):
        cliente = Cliente.objects.create(
            nombre_c='Cliente con reserva',
            telefono='123456',
            correo='reserva@example.com',
        )
        servicio = Servicio.objects.create(
            nombre_s='Servicio reservado',
            descripcion='Servicio con reserva asociada',
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=self.personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=18000,
        )
        reserva = Reserva.objects.create(
            id_cliente=cliente,
            id_personal=self.personal,
            id_personal_servicio=asignacion,
            fecha='2027-01-15',
            hora='10:00',
        )

        response = self.client.post(
            reverse('servicio_eliminar', args=[servicio.pk]),
            follow=True,
        )

        self.assertRedirects(response, reverse('servicios_admin'))
        self.assertTrue(Servicio.objects.filter(pk=servicio.pk).exists())
        self.assertTrue(Reserva.objects.filter(pk=reserva.pk).exists())
        self.assertContains(response, 'tiene reservas asociadas')

    def test_listado_muestra_servicios_guardados(self):
        categoria = CategoriaServicio.objects.create(nombre='Uñas')
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
            categoria=categoria,
        )

        response = self.client.get(reverse('servicios_admin'))

        self.assertContains(response, 'Manicure')
        self.assertContains(response, 'Uñas')
        self.assertContains(response, 'Precio pendiente de asignar')

    def test_listado_muestra_precio_asignado_a_profesional(self):
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        personal = Personal.objects.create(
            nombre='Profesional',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )
        ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=18000,
        )

        response = self.client.get(reverse('servicios_admin'))

        self.assertContains(response, '$18000 CLP')

    def test_buscar_servicios_por_nombre_categoria_o_profesional(self):
        categoria = CategoriaServicio.objects.create(nombre='Pestañas & cejas')
        servicio = Servicio.objects.create(nombre_s='Lifting', descripcion='Tratamiento', categoria=categoria)
        Servicio.objects.create(nombre_s='Manicure', descripcion='Otro tratamiento')
        otro = Personal.objects.create(
            nombre='Especialista invitada', id_rol=self.personal.id_rol, años_experiencia=2,
        )
        ServicioPersonal.objects.bulk_create([
            ServicioPersonal(
                id_personal=profesional, id_servicio=servicio, duracion_aproximada=45, precio=precio,
            )
            for profesional, precio in ((self.personal, 22000), (otro, 18000))
        ])
        url = reverse('servicios_admin')

        for busqueda in ('lifting', 'Pestañas & cejas', 'profesional a cargo'):
            with self.subTest(busqueda=busqueda):
                respuesta = self.client.get(url, {'q': busqueda})
                resultados = list(respuesta.context['servicios'])
                self.assertEqual(resultados, [servicio])
                self.assertEqual((resultados[0].precio_minimo, resultados[0].precio_maximo), (18000, 22000))
                self.assertContains(respuesta, 'Especialista invitada')

        respuesta = self.client.get(url, {'q': 'sin coincidencias'})
        self.assertContains(respuesta, 'No hay servicios que coincidan con la búsqueda.')

        filtros = {'categoria': categoria.pk, 'profesional': self.personal.pk}
        respuesta = self.client.get(url, {**filtros, 'q': 'lifting'})
        resultado, = respuesta.context['servicios']
        self.assertEqual(resultado, servicio)
        self.assertEqual((resultado.precio_minimo, resultado.precio_maximo), (18000, 22000))
        self.assertContains(respuesta, f'<option value="{categoria.pk}" selected>Pestañas &amp; cejas</option>', html=True)
        self.assertContains(respuesta, f'<option value="{self.personal.pk}" selected>Profesional a cargo</option>', html=True)

        respuesta = self.client.get(url, {**filtros, 'q': 'manicure'})
        self.assertEqual(list(respuesta.context['servicios']), [])

        respuesta = self.client.get(url, {'profesional': 'no-valido'})
        self.assertTrue(respuesta.context['filtros'].has_error('profesional'))
        self.assertEqual(list(respuesta.context['servicios']), [])

    def test_eliminar_servicio_muestra_confirmacion_en_get(self):
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )

        url = reverse('servicio_eliminar', args=[servicio.pk])
        listado = self.client.get(reverse('servicios_admin'))
        self.assertContains(listado, f'<a class="btn-outline" href="{url}">Eliminar</a>', html=True)

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '¿Deseas eliminar este servicio?')
        self.assertTrue(Servicio.objects.filter(pk=servicio.pk).exists())

    def test_gestion_de_servicios_requiere_sesion_de_administrador(self):
        self.client.logout()

        response = self.client.get(reverse('servicio_crear'))

        self.assertRedirects(
            response,
            f'{reverse("login")}?next={reverse("servicio_crear")}',
        )


@override_settings(TEXTBEE_API_KEY='textbee-pruebas', TEXTBEE_LIMITE_DIARIO=45, SMS_MODO_CONSOLA=False)
class ClienteReservaTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='cliente@example.com',
            email='cliente@example.com',
            password='test-password',
        )
        self.cliente = Cliente.objects.create(
            nombre_c='Cliente de reserva',
            telefono='+56912345678',
            correo='cliente@example.com',
            usuario=user,
        )
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        personal = Personal.objects.create(
            nombre='Profesional',
            credenciales='',
            años_experiencia=2,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )
        self.asignacion = ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=servicio,
            duracion_aproximada=45,
            precio=18000,
        )
        self.etiqueta = Etiqueta.objects.create(
            nombre='Primera visita',
            color='#D9C7CC',
        )
        self.client.force_login(user)

    def test_cliente_puede_reservar_servicio_sin_seccion_de_etiquetas(self):
        response = self.client.post(reverse('agendar_cita'), {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': self.asignacion.pk,
            'fecha': '2027-01-15',
            'hora': '10:00',
        })

        reserva = Reserva.objects.get()
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.assertEqual(reserva.id_cliente, self.cliente)
        self.assertEqual(reserva.id_personal_servicio, self.asignacion)
        self.assertEqual(reserva.id_personal, self.asignacion.id_personal)
        self.assertFalse(reserva.etiquetas.exists())
        self.assertNotContains(
            self.client.get(reverse('ver_citas_cliente')),
            'Etiquetas',
        )

    def test_busqueda_de_citas_inicia_vacia(self):
        response = self.client.get(reverse('ver_citas_cliente'))

        self.assertEqual(response.context['q'], '')
        self.assertContains(response, 'value=""')

    @patch('agenda.sms.randbelow', return_value=482731)
    @patch('agenda.sms._enviar_textbee')
    def test_cuenta_cliente_verifica_el_nuevo_telefono_antes_de_cambiarlo(self, enviar, generador):
        response = self.client.post(reverse('mi_cuenta'), {
            'nombre_c': 'Cliente de reserva',
            'telefono': '+56999998888',
            'correo': 'cliente@example.com',
        })

        verificar = reverse('verificar_codigo')
        self.assertRedirects(response, verificar)
        enviar.assert_called_once_with('+56999998888', '482731')
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.telefono, '+56912345678')
        self.assertContains(self.client.post(verificar, {'codigo': '000000'}), 'El código es incorrecto')
        response_cuenta = self.client.post(verificar, {'codigo': '482731'}, follow=True)
        self.assertRedirects(response_cuenta, reverse('mi_cuenta'))
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.telefono, '+56999998888')
        self.assertFalse(self.cliente.usuario.has_usable_password())
        self.assertContains(
            response_cuenta,
            'Tu nuevo celular quedó verificado',
        )

    def test_mi_cuenta_requiere_sesion_de_cliente(self):
        self.client.logout()

        response = self.client.get(reverse('mi_cuenta'))

        self.assertRedirects(
            response,
            f'{reverse("login_cliente")}?next={reverse("mi_cuenta")}',
        )

    def test_editar_nombre_y_correo_en_mi_cuenta_conserva_la_clave(self):
        usuario = self.cliente.usuario
        clave_original = usuario.password
        datos = {
            'nombre_c': 'Nombre actualizado',
            'telefono': self.cliente.telefono,
            'correo': 'actualizado@example.invalid',
        }
        self.assertRedirects(self.client.post(reverse('mi_cuenta'), datos), reverse('mi_cuenta'))
        usuario.refresh_from_db()
        self.cliente.refresh_from_db()
        self.assertEqual(usuario.password, clave_original)
        self.assertEqual((self.cliente.nombre_c, self.cliente.correo), (datos['nombre_c'], datos['correo']))

    def test_editar_cuenta_rechaza_el_contacto_de_otro_cliente(self):
        Cliente.objects.create(
            nombre_c='Otra cuenta',
            telefono='56 9 4444 5555',
            correo='otro@example.invalid',
        )
        datos = {
            'nombre_c': self.cliente.nombre_c,
            'telefono': '+56 9 4444 5555',
            'correo': 'OTRO@example.invalid',
        }
        response = self.client.post(reverse('mi_cuenta'), datos)
        self.assertContains(response, 'Este teléfono ya está en uso')
        self.assertContains(response, 'Este correo ya está en uso')
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.telefono, '+56912345678')
        self.assertEqual(self.cliente.correo, 'cliente@example.com')

    def test_editar_telefono_desde_administracion_actualiza_el_acceso_del_cliente(self):
        self.cliente.usuario.set_password(self.cliente.telefono)
        self.cliente.usuario.save(update_fields=['password'])
        admin = crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='gestion-clientes')
        self.client.force_login(admin)
        response = self.client.post(reverse('editar_cliente', args=[self.cliente.pk]), {
            'nombre_c': self.cliente.nombre_c,
            'telefono': '+56 9 4444 5555',
            'correo': self.cliente.correo,
        })
        self.assertRedirects(response, reverse('clientes_admin'))
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.telefono, '+56944445555')
        self.assertFalse(self.cliente.usuario.has_usable_password())

    def test_cliente_puede_eliminar_cuenta_con_citas_canceladas(self):
        usuario_id = self.cliente.usuario_id
        abono = PagoAbono.objects.create(valor=3600, fecha=timezone.localdate(), simulado=True)
        cita = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.asignacion.id_personal,
            id_personal_servicio=self.asignacion,
            fecha=timezone.localdate() + timedelta(days=1),
            hora='10:00',
            estado='cancelado',
            id_abono=abono,
        )
        url = reverse('eliminar_cuenta_cliente')
        self.assertContains(self.client.get(url), '¿Desea eliminar su cuenta?')
        self.assertRedirects(self.client.post(url), reverse('home'))
        self.assertFalse(get_user_model().objects.filter(pk=usuario_id).exists())
        self.assertNotIn('_auth_user_id', self.client.session)
        self.cliente.refresh_from_db()
        self.assertEqual((self.cliente.nombre_c, self.cliente.telefono, self.cliente.correo),
                         ('Cuenta eliminada', '', ''))
        self.assertIsNone(self.cliente.usuario_id)
        cita.refresh_from_db()
        self.assertEqual((cita.estado, cita.id_abono_id), ('cancelado', abono.pk))

    def test_cliente_no_puede_eliminar_cuenta_con_citas_pendientes_o_confirmadas(self):
        cita = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.asignacion.id_personal,
            id_personal_servicio=self.asignacion,
            fecha=timezone.localdate() + timedelta(days=1),
            hora='10:00',
        )
        url = reverse('eliminar_cuenta_cliente')
        for estado in ('pendiente', 'confirmado'):
            with self.subTest(estado=estado):
                cita.estado = estado
                cita.save(update_fields=['estado'])
                response = self.client.post(url, follow=True)
                self.assertRedirects(response, reverse('mi_cuenta'))
                self.assertContains(response, 'Cancela tus reservas pendientes o confirmadas')
                self.assertTrue(get_user_model().objects.filter(pk=self.cliente.usuario_id).exists())

    @patch('agenda.sms.randbelow', return_value=482731)
    @patch('agenda.sms._enviar_textbee')
    def test_cliente_sin_cuenta_se_crea_automaticamente_al_reservar(self, enviar, generador):
        self.client.logout()
        response = self.client.post(reverse('agendar_cita'), {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': self.asignacion.pk,
            'nombre_cliente': 'Cliente generado',
            'telefono_cliente': '+56987654321',
            'correo_cliente': 'generado@example.com',
            'fecha': '2027-01-15',
            'hora': '10:00',
        })

        self.assertRedirects(response, reverse('verificar_codigo'))
        self.assertFalse(Cliente.objects.filter(correo='generado@example.com').exists())
        enviar.assert_called_once_with('+56987654321', '482731')
        response = self.client.post(reverse('verificar_codigo'), {'codigo': '482731'})
        cliente = Cliente.objects.get(correo='generado@example.com')
        reserva = Reserva.objects.get(id_cliente=cliente)
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.assertEqual(cliente.nombre_c, 'Cliente generado')
        self.assertEqual(cliente.telefono, '+56987654321')
        self.assertEqual(reserva.id_personal_servicio, self.asignacion)
        self.assertFalse(reserva.etiquetas.exists())

    def test_cliente_no_puede_reservar_horario_ya_ocupado(self):
        fecha_cita = timezone.localdate() + timedelta(days=1)
        Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal_servicio=self.asignacion,
            id_personal=self.asignacion.id_personal,
            fecha=fecha_cita,
            hora='09:00',
        )
        response = self.client.post(reverse('agendar_cita'), {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': self.asignacion.pk,
            'fecha': fecha_cita.isoformat(),
            'hora': '09:00',
            'etiquetas': [self.etiqueta.pk],
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ese profesional ya tiene una cita en ese horario.')
        self.assertEqual(Reserva.objects.count(), 1)

    def test_fecha_pasada_no_permitida(self):
        fecha_pasada = timezone.localdate() - timedelta(days=1)
        response = self.client.post(reverse('agendar_cita'), {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': self.asignacion.pk,
            'fecha': fecha_pasada.isoformat(),
            'hora': '10:00',
            'etiquetas': [self.etiqueta.pk],
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'La fecha de la cita no puede estar en el pasado.')
        self.assertFalse(Reserva.objects.exists())

    def test_agendamiento_muestra_solo_horas_libres_y_rechaza_horas_que_ya_pasaron(self):
        url = reverse('agendar_cita')
        fecha = timezone.localdate() + timedelta(days=1)
        Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.asignacion.id_personal,
            id_personal_servicio=self.asignacion,
            fecha=fecha,
            hora='10:00',
        )
        response = self.client.get(url, {'servicio': self.asignacion.pk, 'horarios': fecha.isoformat()})
        horarios = dict(response.json()['horarios'])
        self.assertIn('09:00', horarios)
        self.assertNotIn('10:00', horarios)
        self.assertEqual(self.client.put(url).status_code, 405)

        ahora = timezone.localtime().replace(hour=13, minute=0)
        with patch('agenda.forms.timezone.localtime', return_value=ahora):
            response = self.client.post(url, {
                'profesional': self.asignacion.id_personal_id,
                'id_personal_servicio': self.asignacion.pk,
                'fecha': ahora.date().isoformat(),
                'hora': '09:00',
            })
        self.assertContains(response, 'Elige una hora futura.')
        self.assertEqual(Reserva.objects.count(), 1)

    def test_formulario_cliente_muestra_servicios_y_no_muestra_etiquetas(self):
        response = self.client.get(reverse('agendar_cita'))
        self.assertContains(response, 'El aviso por correo puede tardar unos 5 minutos en llegar.')

        self.assertContains(response, 'Manicure - Profesional')
        self.assertContains(response, 'Profesional')
        self.assertContains(response, 'Elige quién realizará tu servicio.')
        self.assertContains(
            response,
            f'data-profesional="{self.asignacion.id_personal_id}"',
        )
        self.assertNotContains(response, 'Etiquetas')
        self.assertNotContains(response, 'Primera visita')
        self.assertNotContains(response, 'type="checkbox"')
        self.assertContains(response, 'Elige una fecha desde hoy en adelante.')
        self.assertContains(
            response,
            f'min="{timezone.localdate().isoformat()}"',
        )

    def test_cliente_no_puede_elegir_servicio_de_otro_profesional(self):
        otro_profesional = Personal.objects.create(
            nombre='Otra profesional',
            credenciales='Certificación',
            años_experiencia=1,
            id_rol=self.asignacion.id_personal.id_rol,
        )
        otro_servicio = Servicio.objects.create(
            nombre_s='Pedicure',
            descripcion='Cuidado de pies',
        )
        otra_asignacion = ServicioPersonal.objects.create(
            id_personal=otro_profesional,
            id_servicio=otro_servicio,
            duracion_aproximada=30,
            precio=15000,
        )

        response = self.client.post(reverse('agendar_cita'), {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': otra_asignacion.pk,
            'fecha': '2027-01-15',
            'hora': '10:00',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'Selecciona un servicio ofrecido por el profesional elegido.',
        )
        self.assertContains(response, f'data-profesional="{otro_profesional.pk}"')
        self.assertFalse(Reserva.objects.exists())


@override_settings(MERCADO_PAGO_ACTIVO=False)
class ReservaCrudTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='cliente-crud',
            password='test-password',
        )
        self.cliente = Cliente.objects.create(
            nombre_c='Cliente CRUD',
            telefono='+56912345678',
            correo='crud@example.com',
            usuario=user,
        )
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        self.personal = Personal.objects.create(
            nombre='Profesional CRUD',
            credenciales='Certificación',
            años_experiencia=3,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure CRUD',
            descripcion='Servicio para pruebas',
        )
        self.asignacion = ServicioPersonal.objects.create(
            id_personal=self.personal,
            id_servicio=servicio,
            duracion_aproximada=45,
            precio=18000,
        )
        self.etiqueta = Etiqueta.objects.create(nombre='Cliente frecuente')
        self.reserva = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.personal,
            id_personal_servicio=self.asignacion,
            fecha='2027-01-15',
            hora='10:00',
        )
        self.reserva.etiquetas.add(self.etiqueta)
        self.client.force_login(user)

    def test_detalle_muestra_reserva_sin_etiquetas(self):
        response = self.client.get(
            reverse('reserva_detalle', args=[self.reserva.pk]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Manicure CRUD')
        self.assertContains(response, 'Profesional CRUD')
        self.assertNotContains(response, 'Etiquetas')
        self.assertNotContains(response, 'Cliente frecuente')

    def test_filtros_de_mis_citas_funcionan_y_admiten_entradas_invalidas(self):
        url = reverse('ver_citas_cliente')
        servicio = self.asignacion.id_servicio_id
        for filtros in (
            {'q': 'Manicure'},
            {'q': 'Profesional'},
            {'servicio': servicio},
            {'q': 'Manicure', 'servicio': servicio},
        ):
            response = self.client.get(url, filtros)
            self.assertEqual(list(response.context['citas']), [self.reserva])
        for filtros in ({'q': 'sin coincidencia'}, {'servicio': '9' * 5000}):
            response = self.client.get(url, filtros)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(list(response.context['citas']), [])
        self.assertTrue(self.reserva.etiquetas.filter(pk=self.etiqueta.pk).exists())

    def test_editar_reserva_muestra_la_fecha_actual_en_el_formulario(self):
        admin = get_user_model().objects.create_user(
            username='admin-crud',
            password='test-password',
            is_staff=True,
        )
        self.client.force_login(admin)

        response = self.client.get(
            reverse('reserva_editar', args=[self.reserva.pk]),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="2027-01-15"')

    def test_cliente_reagenda_sin_cambiar_las_etiquetas(self):
        etiqueta_nueva = Etiqueta.objects.create(nombre='Reagendada')
        response = self.client.post(
            reverse('reserva_editar', args=[self.reserva.pk]),
            {
                'id_personal_servicio': self.asignacion.pk,
                'fecha': '2027-01-16',
                'hora': '10:00',
                'etiquetas': [etiqueta_nueva.pk],
            },
        )

        self.assertRedirects(
            response,
            reverse('ver_citas_cliente'),
        )
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.fecha.isoformat(), '2027-01-16')
        self.assertEqual(list(self.reserva.etiquetas.all()), [self.etiqueta])
        self.assertEqual(self.reserva.id_cliente, self.cliente)
        registro = RegistrosAuditoria.objects.get(reserva_numero=self.reserva.pk)
        self.assertEqual(registro.cliente_responsable, self.cliente)
        self.assertIn('15/01/2027 a las 10:00 al 16/01/2027 a las 10:00', registro.accion)
        aviso = CorreoAgenda.objects.get(reserva=self.reserva, evento=CorreoAgenda.Evento.REAGENDAMIENTO)
        self.assertIn('16/01/2027', aviso.mensaje)
        self.assertIn('10:00', aviso.mensaje)

    def test_editar_reserva_rechaza_horario_ocupado(self):
        Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.personal,
            id_personal_servicio=self.asignacion,
            fecha='2027-01-15',
            hora='11:00',
        )
        response = self.client.post(
            reverse('reserva_editar', args=[self.reserva.pk]),
            {
                'id_personal_servicio': self.asignacion.pk,
                'fecha': '2027-01-15',
                'hora': '11:00',
                'etiquetas': [self.etiqueta.pk],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ese profesional ya tiene una cita en ese horario.')
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.hora.strftime('%H:%M'), '10:00')

    def test_reagendar_muestra_el_horario_cuando_se_cancela_la_cita_que_lo_ocupa(self):
        ocupada = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.personal,
            id_personal_servicio=self.asignacion,
            fecha=self.reserva.fecha,
            hora='11:00',
            estado='confirmado',
        )
        editar = reverse('reserva_editar', args=[self.reserva.pk])
        fecha = {'horarios': '2027-01-15'}
        formulario = self.client.get(editar)
        self.assertContains(formulario, 'El aviso por correo puede tardar unos 5 minutos en llegar.')
        self.assertNotContains(formulario, 'value="11:00"')
        horarios = dict(self.client.get(editar, fecha).json()['horarios'])
        self.assertIn('10:00', horarios)
        self.assertNotIn('11:00', horarios)

        self.client.post(reverse('reserva_eliminar', args=[ocupada.pk]))
        horarios = dict(self.client.get(editar, fecha).json()['horarios'])
        self.assertIn('11:00', horarios)
        response = self.client.post(editar, {'fecha': fecha['horarios'], 'hora': '11:00'})
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.hora.strftime('%H:%M'), '11:00')

    def test_cancelar_reserva_pendiente_pide_confirmacion_y_conserva_el_historial(self):
        url = reverse('reserva_eliminar', args=[self.reserva.pk])
        confirmacion = self.client.get(url)

        self.assertEqual(confirmacion.status_code, 200)
        self.assertContains(confirmacion, '¿Estás seguro de que quieres cancelar tu cita?')
        self.assertContains(confirmacion, 'El aviso por correo puede tardar unos 5 minutos en llegar.')
        self.assertNotContains(confirmacion, 'reembolso')
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'pendiente')
        cancelacion = self.client.post(url, follow=True)
        self.assertRedirects(cancelacion, reverse('ver_citas_cliente'))
        self.assertContains(cancelacion, 'Tu cita ha sido cancelada.')
        self.assertContains(cancelacion, 'Los avisos de citas y pagos por correo pueden tardar unos 5 minutos en llegar.')
        self.assertNotContains(cancelacion, 'reembolso')
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'cancelado')
        self.client.post(url)
        self.assertEqual(CorreoAgenda.objects.filter(reserva=self.reserva, evento=CorreoAgenda.Evento.CANCELACION).count(), 1)
        registro = RegistrosAuditoria.objects.get(reserva_numero=self.reserva.pk)
        self.assertEqual(registro.accion, 'Se canceló la reserva.')
        self.assertEqual(registro.cliente_responsable, self.cliente)

    def test_admin_puede_eliminar_reserva_y_deja_rastro_en_auditoria(self):
        admin = crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='gestion-reservas')
        self.client.force_login(admin)
        eliminar = reverse('reserva_eliminar', args=[self.reserva.pk])
        self.assertEqual(self.client.get(eliminar).status_code, 200)
        self.assertTrue(Reserva.objects.filter(pk=self.reserva.pk).exists())
        response = self.client.post(eliminar)
        self.assertRedirects(response, reverse('agendar_cita_admin'))
        self.assertFalse(Reserva.objects.filter(pk=self.reserva.pk).exists())
        RegistrosAuditoria.objects.create(accion=f'Se creó la reserva #{self.reserva.pk}. · Usuario: cuenta-anterior')
        RegistrosAuditoria.objects.create(accion=f'Se creó la reserva #{self.reserva.pk}1.')
        historial = self.client.get(reverse('auditoria_admin'), {'reserva': self.reserva.pk})
        self.assertContains(historial, 'Se eliminó la reserva')
        self.assertContains(historial, 'gestion-reservas')
        self.assertContains(historial, 'cuenta-anterior')
        self.assertEqual(len(historial.context['filas_auditoria']), 2)

    def test_auditoria_distingue_registro_manual_y_cambios_de_reserva(self):
        admin = crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='gestora-auditoria')
        self.client.force_login(admin)
        otra_asignacion = ServicioPersonal.objects.create(
            id_personal=self.personal, id_servicio=Servicio.objects.create(nombre_s='Pedicure CRUD'),
            duracion_aproximada=45, precio=18000,
        )
        editar = reverse('reserva_editar', args=[self.reserva.pk])
        datos = {'id_personal_servicio': otra_asignacion.pk, 'fecha': '2027-01-15', 'hora': '10:00'}
        self.assertEqual(self.client.post(editar, {**datos, 'estado': 'confirmado'}).status_code, 302)
        self.assertEqual(self.client.post(editar, {**datos, 'estado': 'confirmado'}).status_code, 302)
        self.assertEqual(self.client.post(editar, {**datos, 'estado': 'cancelado'}).status_code, 302)
        self.assertEqual(self.client.post(editar, {**datos, 'estado': 'confirmado'}).status_code, 302)

        registros = RegistrosAuditoria.objects.filter(reserva_numero=self.reserva.pk)
        self.assertEqual(registros.count(), 5)
        self.assertEqual(set(registros.values_list('responsable', flat=True)), {'gestora-auditoria'})
        url = reverse('auditoria_admin')
        pagos = self.client.get(url, {'reserva': self.reserva.pk, 'tipo': 'pago'})
        self.assertContains(pagos, 'abono de 3600.00 CLP (registrado manualmente)')
        self.assertEqual(len(pagos.context['filas_auditoria']), 1)
        cambios = self.client.get(url, {'reserva': self.reserva.pk, 'tipo': 'modificacion'})
        self.assertContains(cambios, 'Manicure CRUD (Profesional CRUD) a Pedicure CRUD (Profesional CRUD)')
        self.assertContains(self.client.get(url, {'tipo': 'reactivacion'}), 'Se reactivó la reserva.')

    def test_abono_simulado_confirma_y_permite_reagendar_y_cancelar(self):
        pagar = reverse('pagar_cita_cliente')
        response = self.client.post(pagar, {
            'cita': self.reserva.pk,
            'modalidad': 'abono',
        }, follow=True)
        self.assertContains(response, 'Tu cita ha sido confirmada.')
        self.reserva.refresh_from_db()
        self.assertTrue(self.reserva.id_abono.simulado)
        self.assertEqual(self.reserva.monto_abono, 3600)
        self.assertEqual(self.reserva.saldo_restante, 14400)
        self.assertEqual(self.reserva.estado, 'confirmado')

        self.client.force_login(self.cliente.usuario)
        abono_id = self.reserva.id_abono_id

        response = self.client.post(reverse('reserva_editar', args=[self.reserva.pk]), {
            'fecha': self.reserva.fecha.isoformat(),
            'hora': '14:00',
        }, follow=True)
        self.assertContains(response, 'Tu cita ha sido reagendada.')
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'confirmado')
        self.assertEqual(self.reserva.id_abono_id, abono_id)

        cancelar = reverse('reserva_eliminar', args=[self.reserva.pk])
        self.assertNotContains(self.client.get(cancelar), 'reembolso')
        response = self.client.post(cancelar, follow=True)
        self.assertContains(response, 'Tu cita ha sido cancelada.')
        self.assertNotContains(response, 'reembolso')
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'cancelado')
        self.assertEqual(self.reserva.id_abono_id, abono_id)
        self.client.post(pagar, {'cita': self.reserva.pk, 'modalidad': 'total'})
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'cancelado')
        self.assertEqual(self.reserva.modalidad_pago, 'abono')

    def test_cliente_puede_pagar_el_saldo_una_vez_despues_de_abonar(self):
        pagar = reverse('pagar_cita_cliente')
        response = self.client.post(pagar, {'cita': self.reserva.pk, 'modalidad': 'abono'}, follow=True)
        self.assertContains(response, 'Pagar saldo')

        response = self.client.get(pagar, {'cita': self.reserva.pk})
        self.assertContains(response, 'Completar pago')
        self.assertContains(response, 'value="saldo"')
        self.assertNotContains(response, 'Abonar el 20 %')

        datos = {'cita': self.reserva.pk, 'modalidad': 'saldo'}
        response = self.client.post(pagar, datos, follow=True)
        self.assertContains(response, 'El saldo de tu cita quedó pagado.')
        self.assertNotContains(response, 'Pagar saldo')
        self.client.post(pagar, datos)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'confirmado')
        self.assertEqual(self.reserva.id_abono.valor, 3600)
        self.assertEqual(self.reserva.id_abono.saldo_pagado, 14400)
        self.assertEqual(self.reserva.saldo_restante, 0)
        registros = RegistrosAuditoria.objects.filter(reserva_numero=self.reserva.pk, cliente_responsable=self.cliente)
        self.assertEqual(registros.count(), 2)
        self.assertTrue(registros.filter(accion='Se registró un pago del saldo de 14400.00 CLP (simulado).').exists())

    @override_settings(PRODUCCION=False)
    def test_pago_total_confirma_la_cita_y_deja_saldo_cero(self):
        pagar = reverse('pagar_cita_cliente')
        response = self.client.get(pagar, {'cita': self.reserva.pk})
        self.assertContains(response, 'Abonar el 20 %')
        self.assertContains(response, 'Pagar el total')
        response = self.client.post(pagar, {'cita': self.reserva.pk, 'modalidad': 'total'})
        self.assertRedirects(response, reverse('ver_citas_cliente'))

        self.asignacion.precio = 20000
        self.asignacion.save(update_fields=['precio'])
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'confirmado')
        self.assertEqual(self.reserva.id_abono.valor, 18000)
        self.assertEqual(self.reserva.saldo_restante, 0)
        registro = RegistrosAuditoria.objects.get(reserva_numero=self.reserva.pk)
        self.assertEqual(registro.accion, 'Se registró un pago total de 18000.00 CLP (simulado).')
        aviso = CorreoAgenda.objects.get(reserva=self.reserva, evento=CorreoAgenda.Evento.TOTAL)
        self.assertIn('$18.000,00 CLP', aviso.mensaje)

        self.client.force_login(self.cliente.usuario)
        self.assertContains(self.client.get(pagar), 'No tienes citas disponibles para pagar.')

    def test_abono_configurable_no_cambia_un_pago_registrado(self):
        url = reverse('configuracion_admin')
        admin = crear_usuario_con_grupo(GRUPO_DUENA, username='gestora-abonos')
        gestion = Client()
        gestion.force_login(admin)
        self.assertEqual(self.client.post(url, {'porcentaje': 30}).status_code, 403)
        self.assertContains(gestion.get(url), 'value="20"')
        self.assertContains(gestion.post(url, {'accion': 'abono', 'porcentaje': 101}), 'El porcentaje debe estar entre 1 y 100.')
        self.assertEqual(ConfiguracionAbono.porcentaje_actual(), 20)
        self.assertRedirects(gestion.post(url, {'accion': 'abono', 'porcentaje': 30}), url)
        self.assertTrue(RegistrosAuditoria.objects.filter(accion__contains='del 20 % al 30 %').exists())

        pagar = reverse('pagar_cita_cliente')
        checkout = reverse('reserva_confirmar_cliente', args=[self.reserva.pk])
        self.assertContains(self.client.get(checkout), 'Abonar el 30 %')
        datos = {'cita': self.reserva.pk, 'modalidad': 'abono'}
        self.assertRedirects(self.client.post(pagar, {**datos, 'porcentaje_abono': '20'}), checkout)
        self.reserva.refresh_from_db()
        self.assertIsNone(self.reserva.id_abono_id)
        self.assertRedirects(
            self.client.post(pagar, {**datos, 'porcentaje_abono': '30'}), reverse('ver_citas_cliente'),
        )
        self.assertRedirects(gestion.post(url, {'accion': 'abono', 'porcentaje': 40}), url)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.porcentaje_abono_acordado, 30)
        self.assertEqual(self.reserva.monto_abono, 5400)
        self.assertEqual(self.reserva.saldo_restante, 12600)
        self.assertRedirects(
            self.client.post(pagar, {**datos, 'modalidad': 'saldo'}), reverse('ver_citas_cliente'),
        )
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.saldo_restante, 0)

    def test_abono_del_cien_por_ciento_muestra_solo_pago_completo(self):
        ConfiguracionAbono.objects.create(porcentaje=100)
        url = reverse('reserva_confirmar_cliente', args=[self.reserva.pk])
        response = self.client.get(url)
        self.assertContains(response, '<input type="hidden" name="modalidad" value="total">', html=True)
        self.assertNotContains(response, 'Abonar el')

    def test_reserva_con_pago_anterior_conserva_el_porcentaje_inicial(self):
        ConfiguracionAbono.objects.create(porcentaje=30)
        abono = PagoAbono.objects.create(valor=3600, fecha=self.reserva.fecha)
        self.reserva.id_abono = abono
        self.reserva.save(update_fields=['id_abono'])
        self.assertEqual(self.reserva.porcentaje_abono, 20)
        self.assertEqual(self.reserva.saldo_restante, 14400)

    def test_cliente_no_accede_a_reserva_ajena(self):
        enlace_pago = reverse('reserva_confirmar_cliente', args=[self.reserva.pk])
        self.assertContains(self.client.get(enlace_pago), 'Manicure CRUD')
        otro_usuario = get_user_model().objects.create_user(
            username='otro-cliente',
            password='test-password',
        )
        Cliente.objects.create(
            nombre_c='Otro cliente',
            telefono='+56987654321',
            correo='otro@example.com',
            usuario=otro_usuario,
        )
        self.client.force_login(otro_usuario)

        for ruta in ('reserva_detalle', 'reserva_editar', 'reserva_eliminar'):
            with self.subTest(ruta=ruta):
                response = self.client.get(
                    reverse(ruta, args=[self.reserva.pk]),
                )
                self.assertEqual(response.status_code, 403)

        pagar = reverse('pagar_cita_cliente')
        self.assertNotContains(self.client.get(pagar), 'Manicure CRUD')
        self.assertEqual(self.client.get(enlace_pago).status_code, 404)
        self.assertEqual(self.client.get(pagar, {'cita': self.reserva.pk}).status_code, 404)
        response = self.client.post(pagar, {'cita': self.reserva.pk, 'modalidad': 'total'})
        self.assertEqual(response.status_code, 404)
        horarios = self.client.get(
            reverse('reserva_editar', args=[self.reserva.pk]), {'horarios': '2027-01-15'},
        )
        self.assertEqual(horarios.status_code, 403)

    def test_pago_requiere_csrf_rechaza_put_y_no_duplica_abonos(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.cliente.usuario)
        pagar = reverse('pagar_cita_cliente')
        datos = {'cita': self.reserva.pk, 'modalidad': 'abono'}
        self.assertEqual(cliente.post(pagar, datos).status_code, 403)
        self.assertFalse(PagoAbono.objects.exists())

        formulario = cliente.get(pagar, {'cita': self.reserva.pk})
        token = str(formulario.context['csrf_token'])
        encabezados = {'X-CSRFToken': token}
        for ruta in (pagar, reverse('agendar_cita'), reverse('reserva_editar', args=[self.reserva.pk])):
            with self.subTest(ruta=ruta):
                self.assertEqual(cliente.put(ruta, headers=encabezados).status_code, 405)

        self.assertRedirects(cliente.post(pagar, datos, headers=encabezados), reverse('ver_citas_cliente'))
        self.assertRedirects(cliente.post(pagar, datos, headers=encabezados), pagar)
        self.reserva.refresh_from_db()
        self.assertEqual(PagoAbono.objects.count(), 1)
        self.assertTrue(self.reserva.id_abono.simulado)

    @override_settings(
        MERCADO_PAGO_ACTIVO=True,
        MERCADO_PAGO_ACCESS_TOKEN='token-de-prueba',
        MERCADO_PAGO_WEBHOOK_SECRET='firma-de-prueba',
        MERCADO_PAGO_PUBLIC_URL='https://rg-beauty.example',
    )
    @patch('agenda.mercado_pago._api')
    def test_abono_mercado_pago_se_verifica_solo_con_notificacion_aprobada(self, api):
        enlace = 'https://www.mercadopago.cl/checkout/v1/redirect?pref_id=123'
        api.return_value = {'init_point': enlace}
        response = self.client.post(reverse('pagar_cita_cliente'), {
            'cita': self.reserva.pk,
            'modalidad': 'abono',
        })
        self.assertRedirects(response, enlace, fetch_redirect_response=False)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'pendiente')
        self.assertEqual(self.reserva.importe_mercado_pago, 3600)
        self.assertEqual(api.call_args.args[1]['items'][0]['unit_price'], 3600)

        webhook = reverse('mercado_pago_webhook') + '?data.id=1234'
        api.reset_mock()
        self.assertEqual(self.client.post(webhook).status_code, 403)
        api.assert_not_called()
        marca = '1780000000000'
        firma = hmac.new(
            b'firma-de-prueba', f'id:1234;request-id:prueba;ts:{marca};'.encode(), hashlib.sha256,
        ).hexdigest()
        encabezados = {'x-request-id': 'prueba', 'x-signature': f'ts={marca},v1={firma}'}
        api.return_value = {
            'id': 1234,
            'status': 'pending',
            'currency_id': 'CLP',
            'external_reference': str(self.reserva.referencia_mercado_pago),
            'transaction_amount': 3600,
        }
        self.assertEqual(self.client.post(webhook, headers=encabezados).status_code, 200)
        api.return_value.update(status='approved', transaction_amount=100)
        self.assertEqual(self.client.post(webhook, headers=encabezados).status_code, 200)
        self.reserva.refresh_from_db()
        self.assertIsNone(self.reserva.id_abono_id)

        api.return_value['transaction_amount'] = 3600
        self.assertEqual(self.client.post(webhook, headers=encabezados).status_code, 200)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'confirmado')
        self.assertEqual(self.reserva.id_abono.pago_mercado_pago, '1234')
        self.assertEqual(self.reserva.saldo_restante, 14400)
        abono_id = self.reserva.id_abono_id
        self.assertEqual(self.client.post(webhook, headers=encabezados).status_code, 200)
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.id_abono_id, abono_id)
        registro = RegistrosAuditoria.objects.get(reserva_numero=self.reserva.pk)
        self.assertEqual(registro.responsable, 'Mercado Pago')
        self.assertEqual(registro.cliente_responsable, self.cliente)
        self.assertEqual(registro.accion, 'Se registró un abono de 3600.00 CLP (validado por Mercado Pago).')
        admin = crear_usuario_con_grupo(GRUPO_DUENA, username='auditoria-pagos')
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('auditoria_admin'), {'tipo': 'pago'}),
                            'Mercado Pago · Reserva de Cliente CRUD')
        aviso = CorreoAgenda.objects.get(reserva=self.reserva, evento=CorreoAgenda.Evento.ABONO)
        self.assertIn('$3.600,00 CLP', aviso.mensaje)
        self.assertIn('$14.400,00 CLP', aviso.mensaje)

    @override_settings(
        MERCADO_PAGO_ACTIVO=True,
        MERCADO_PAGO_ACCESS_TOKEN='token-de-prueba',
        MERCADO_PAGO_WEBHOOK_SECRET='firma-de-prueba',
        MERCADO_PAGO_PUBLIC_URL='https://rg-beauty.example',
    )
    @patch('agenda.mercado_pago._api')
    def test_saldo_de_un_abono_previo_de_mercado_pago_se_confirma_una_vez(self, api):
        abono = PagoAbono.objects.create(valor=4800, fecha=timezone.localdate(), pago_mercado_pago='1234')
        self.reserva.id_abono = abono
        self.reserva.precio_acordado = 24000
        self.reserva.modalidad_pago = Reserva.ModalidadPago.ABONO
        self.reserva.estado = 'confirmado'
        self.reserva.referencia_mercado_pago = uuid4()
        self.reserva.importe_mercado_pago = 4800
        enlace_abono = 'https://www.mercadopago.cl/checkout/v1/redirect?pref_id=123'
        self.reserva.enlace_mercado_pago = enlace_abono
        self.reserva.save()
        self.reserva.refresh_from_db()

        mis_citas = reverse('ver_citas_cliente')
        pagar = reverse('pagar_cita_cliente')
        checkout_url = reverse('reserva_confirmar_cliente', args=[self.reserva.pk])
        datos = {'cita': self.reserva.pk, 'modalidad': 'saldo'}
        with self.settings(MERCADO_PAGO_ACTIVO=False):
            self.assertNotContains(self.client.get(mis_citas), 'Pagar saldo')
            self.assertRedirects(self.client.post(pagar, datos), mis_citas)
            api.assert_not_called()

        self.assertContains(self.client.get(mis_citas), 'Pagar saldo')
        self.assertContains(self.client.get(reverse('reserva_detalle', args=[self.reserva.pk])), 'Pagar saldo')
        pantalla_pago = self.client.get(checkout_url)
        self.assertContains(pantalla_pago, 'Completar pago')
        self.assertContains(pantalla_pago, 'Una vez aprobado el pago, el aviso por correo puede tardar unos 5 minutos en llegar.')
        self.assertNotContains(pantalla_pago, enlace_abono)
        self.assertNotContains(pantalla_pago, 'medio_simulado')

        enlace_saldo = 'https://www.mercadopago.cl/checkout/v1/redirect?pref_id=saldo'
        api.return_value = {'id': '12345-saldo', 'init_point': enlace_saldo}
        self.assertRedirects(self.client.post(pagar, datos), enlace_saldo, fetch_redirect_response=False)
        checkout = PagoSaldoMercadoPago.objects.get(abono=abono)
        referencia = f'saldo-{checkout.referencia}'
        self.assertEqual(api.call_args.args[0], '/checkout/preferences')
        self.assertEqual(api.call_args.args[1]['items'][0]['unit_price'], 19200)
        self.assertEqual(api.call_args.args[1]['external_reference'], referencia)
        self.assertRedirects(self.client.post(pagar, datos), enlace_saldo, fetch_redirect_response=False)
        api.assert_called_once()
        self.assertContains(self.client.get(checkout_url), 'Continuar en Mercado Pago')

        otro_usuario = get_user_model().objects.create_user(username='otra-cuenta-saldo')
        Cliente.objects.create(nombre_c='Otra cuenta', usuario=otro_usuario)
        otro = Client()
        otro.force_login(otro_usuario)
        self.assertEqual(otro.get(checkout_url).status_code, 404)
        self.assertEqual(otro.post(pagar, datos).status_code, 404)
        api.assert_called_once()

        self.reserva.hora = time(11)
        self.reserva.save(update_fields=['hora'])
        self.assertRedirects(self.client.post(pagar, datos), enlace_saldo, fetch_redirect_response=False)
        self.assertEqual(api.call_args.args[0], '/checkout/preferences/12345-saldo')
        self.assertEqual(api.call_args.kwargs['metodo'], 'PUT')
        checkout.refresh_from_db()
        self.assertEqual(checkout.vence_en, timezone.make_aware(datetime.combine(self.reserva.fecha, time(11))))
        self.assertEqual(PagoSaldoMercadoPago.objects.filter(abono=abono).count(), 1)

        def notificar(pago_id, **campos):
            api.return_value = {
                'id': pago_id, 'status': 'approved', 'currency_id': 'CLP',
                'external_reference': referencia, 'transaction_amount': 19200, **campos,
            }
            marca = '1780000000000'
            firma = hmac.new(
                b'firma-de-prueba', f'id:{pago_id};request-id:prueba;ts:{marca};'.encode(), hashlib.sha256,
            ).hexdigest()
            ruta = reverse('mercado_pago_webhook') + f'?data.id={pago_id}'
            return self.client.post(ruta, headers={'x-request-id': 'prueba', 'x-signature': f'ts={marca},v1={firma}'})

        for campos in ({'status': 'pending'}, {'transaction_amount': '19200.01'}, {'currency_id': 'USD'}):
            self.assertEqual(notificar(2345, **campos).status_code, 200)
            self.reserva.refresh_from_db()
            self.assertEqual(self.reserva.saldo_restante, 19200)

        self.assertEqual(notificar(1234, external_reference=str(self.reserva.referencia_mercado_pago),
                                   transaction_amount=4800).status_code, 200)
        self.assertEqual(notificar(2345).status_code, 200)
        self.assertEqual(notificar(2345).status_code, 200)
        with self.assertLogs('agenda.mercado_pago', level='WARNING'):
            self.assertEqual(notificar(3456).status_code, 200)
        self.reserva.refresh_from_db()
        checkout.refresh_from_db()
        self.assertEqual(self.reserva.id_abono_id, abono.pk)
        self.assertEqual(self.reserva.id_abono.pago_mercado_pago, '1234')
        self.assertEqual(checkout.pago_mercado_pago, '2345')
        self.assertEqual(self.reserva.id_abono.saldo_pagado, 19200)
        self.assertEqual(self.reserva.saldo_restante, 0)
        registro = RegistrosAuditoria.objects.get(reserva_numero=self.reserva.pk)
        self.assertEqual(registro.accion, 'Se registró un pago del saldo de 19200.00 CLP (validado por Mercado Pago).')
        aviso = CorreoAgenda.objects.get(reserva=self.reserva, evento=CorreoAgenda.Evento.SALDO)
        self.assertIn('$19.200,00 CLP', aviso.mensaje)
        self.assertIn('totalmente pagada', aviso.mensaje)
        self.assertNotContains(self.client.get(mis_citas), 'Pagar saldo')
        api.reset_mock()
        self.assertRedirects(self.client.post(pagar, datos), pagar)
        api.assert_not_called()


class ReservaConcurrenciaTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_bloqueo_confirmado_durante_el_agendamiento_se_respeta_al_guardar(self):
        personal = Personal.objects.create(
            nombre='Profesional de prueba', años_experiencia=1,
            id_rol=Rol.objects.create(nombre_rol='Rol de prueba'),
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=personal, id_servicio=Servicio.objects.create(nombre_s='Servicio de prueba'),
            duracion_aproximada=60, precio=5000,
        )
        fecha = (timezone.localdate() + timedelta(days=1)).isoformat()
        admin = crear_usuario_con_grupo(GRUPO_DUENA, username='admin-bloqueo-concurrente')
        self.client.force_login(admin)
        formulario_validado = Event()
        bloqueo_guardado = Event()
        validar = ReservaClienteForm.is_valid

        def esperar_bloqueo(formulario):
            valido = validar(formulario)
            formulario_validado.set()
            if not bloqueo_guardado.wait(10):
                raise TimeoutError('El bloqueo no terminó a tiempo.')
            return valido

        def reservar():
            try:
                return Client().post(reverse('agendar_cita'), {
                    'profesional': personal.pk, 'id_personal_servicio': asignacion.pk,
                    'fecha': fecha, 'hora': '10:00', 'nombre_cliente': 'Cliente de prueba',
                    'telefono_cliente': '+56 9 1234 5678', 'correo_cliente': 'cliente@example.invalid',
                })
            finally:
                connections.close_all()

        configuracion = reverse('configuracion_admin')
        with patch.object(ReservaClienteForm, 'is_valid', esperar_bloqueo):
            with ThreadPoolExecutor(max_workers=1) as hilo:
                solicitud = hilo.submit(reservar)
                try:
                    self.assertTrue(formulario_validado.wait(10))
                    self.assertRedirects(self.client.post(configuracion, {'fecha': fecha, 'tipo': 'dia'}), configuracion)
                finally:
                    bloqueo_guardado.set()
                respuesta = solicitud.result(timeout=10)

        self.assertContains(respuesta, 'La agenda está bloqueada para ese horario.')
        self.assertFalse(Reserva.objects.exists())
        self.assertFalse(Cliente.objects.exists())

    @skipUnlessDBFeature('has_select_for_update')
    def test_rechaza_dos_reservas_simultaneas_para_el_mismo_horario(self):
        self.comprobar_competencia_por_horario(('10:00', '10:00'))

    @skipUnlessDBFeature('has_select_for_update')
    def test_rechaza_dos_reservas_simultaneas_con_traslape(self):
        self.comprobar_competencia_por_horario(('10:00', '11:00'))

    @override_settings(TEXTBEE_API_KEY='textbee-pruebas', TEXTBEE_LIMITE_DIARIO=45, SMS_MODO_CONSOLA=False)
    @patch('agenda.sms.randbelow', return_value=482731)
    @patch('agenda.sms._enviar_textbee')
    def comprobar_competencia_por_horario(self, horarios, enviar, generador):
        personal = Personal.objects.create(
            nombre='Profesional de prueba', credenciales='', años_experiencia=1,
            id_rol=Rol.objects.create(nombre_rol='Rol de prueba', descripcion=''),
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=Servicio.objects.create(nombre_s='Servicio de prueba', descripcion=''),
            duracion_aproximada=90,
            precio=5000,
        )
        fecha = timezone.localdate() + timedelta(days=1)
        datos = {
            'profesional': personal.pk,
            'id_personal_servicio': asignacion.pk,
            'fecha': fecha.isoformat(),
        }
        barrera = Barrier(2, timeout=10)
        validar = ReservaClienteForm.is_valid

        def validar_en_paralelo(formulario):
            valido = validar(formulario)
            barrera.wait()
            return valido

        def iniciar_reserva(indice):
            navegador = Client()
            respuesta = navegador.post(reverse('agendar_cita'), {
                **datos,
                'hora': horarios[indice - 1],
                'nombre_cliente': f'Cliente de prueba {indice}',
                'telefono_cliente': f'+56 9 1234 567{indice}',
                'correo_cliente': f'cliente{indice}@example.invalid',
            })
            self.assertRedirects(respuesta, reverse('verificar_codigo'))
            return navegador

        navegadores = [iniciar_reserva(indice) for indice in (1, 2)]

        def reservar(navegador):
            try:
                return navegador.post(reverse('verificar_codigo'), {'codigo': '482731'})
            finally:
                connections.close_all()

        with patch.object(ReservaClienteForm, 'is_valid', validar_en_paralelo):
            with ThreadPoolExecutor(max_workers=2) as hilos:
                respuestas = list(hilos.map(reservar, navegadores, timeout=20))
        self.assertCountEqual([respuesta.status_code for respuesta in respuestas], [200, 302])
        rechazada = next(respuesta for respuesta in respuestas if respuesta.status_code == 200)
        self.assertContains(rechazada, 'Ese profesional ya tiene una cita en ese horario.')
        self.assertEqual(Reserva.objects.filter(
            id_personal=personal, fecha=fecha,
        ).exclude(estado='cancelado').count(), 1)


class AdminLiveDataTests(TestCase):
    def setUp(self):
        self.admin = crear_usuario_con_grupo(
            GRUPO_DESARROLLADORES,
            username='administradora',
            password='test-password',
        )
        self.client.force_login(self.admin)
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        self.personal = Personal.objects.create(
            nombre='Profesional real',
            credenciales='Certificación',
            años_experiencia=5,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Servicio real',
            descripcion='Servicio para prueba',
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=self.personal,
            id_servicio=servicio,
            duracion_aproximada=60,
            precio=25000,
        )
        self.cliente = Cliente.objects.create(
            nombre_c='Cliente real',
            telefono='+56911112222',
            correo='real@example.com',
        )
        self.reserva = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.personal,
            id_personal_servicio=asignacion,
            fecha=timezone.localdate(),
            hora='09:00',
            estado='confirmado',
        )

    def test_dashboard_muestra_metricas_calculadas_de_la_base(self):
        response = self.client.get(reverse('vista_administracion'))

        self.assertContains(response, 'Citas de hoy')
        self.assertContains(response, '1')
        self.assertNotContains(response, 'Indicadores operacionales')
        self.assertNotContains(response, 'DATOS DE DEMOSTRACIÓN')
        self.assertNotContains(response, '68 %')
        self.assertNotContains(response, '4,5 h')

    def test_administracion_renderiza_las_vistas_de_gestion(self):
        servicio = self.reserva.id_personal_servicio.id_servicio_id
        rutas = {
            'clientes_admin': None,
            'editar_cliente': self.cliente.pk,
            'profesionales_admin': None,
            'profesional_crear': None,
            'profesionales_editar': self.personal.pk,
            'profesionales_eliminar': self.personal.pk,
            'rol_crear': None,
            'servicios_admin': None,
            'servicio_crear': None,
            'servicio_editar': servicio,
            'servicio_eliminar': servicio,
            'categoria_servicio_crear': None,
            'auditoria_admin': None,
            'notificaciones_admin': None,
        }
        for ruta, pk in rutas.items():
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.get(reverse(ruta, args=[pk] if pk is not None else None)).status_code, 200)

    def test_dashboard_muestra_graficos_de_demanda_y_estado_vacio(self):
        response = self.client.get(reverse('vista_administracion'))
        graficos = response.context['graficos_demanda']

        self.assertEqual(len(graficos), 4)
        self.assertEqual(graficos[0]['filas'][0]['etiqueta'], '09:00')
        self.assertEqual(graficos[0]['filas'][0]['cantidad'], 1)
        self.assertTrue(graficos[0]['hay_datos'])
        self.assertFalse(graficos[1]['hay_datos'])
        self.assertContains(response, 'Reservas por horario')
        self.assertContains(response, 'dashboard-demand-series')
        self.assertContains(response, '<meter min="0" max="1" value="1" aria-hidden="true"></meter>', html=True)
        self.assertNotContains(response, '<rect')
        self.assertContains(response, 'Cancelaciones por día de la semana')
        self.assertNotContains(response, 'Horario más reservado')
        self.assertNotContains(response, 'Día con más reservas')
        self.assertContains(response, 'Todavía no hay datos para este gráfico.')

    def test_dashboard_graficos_y_filtros_distinguen_los_estados_de_pago(self):
        casos = [
            ('abono', 'abono', 5000, 0, 25000, 'pendiente'),
            ('abono', '', 5000, 0, None, 'confirmado'),
            ('pagado', 'abono', 5000, 20000, 25000, 'confirmado'),
            ('pagado', 'total', 25000, 0, 25000, 'confirmado'),
            ('cancelado', 'abono', 5000, 0, 25000, 'cancelado'),
        ]
        esperadas = {'sin_pago': [self.reserva], 'abono': [], 'pagado': []}
        for indice, (grupo, modalidad, monto, saldo, precio, estado) in enumerate(casos, start=1):
            pago = PagoAbono.objects.create(
                valor=monto, saldo_pagado=saldo, fecha=self.reserva.fecha, simulado=True,
            )
            cita = Reserva.objects.create(
                id_cliente=self.cliente,
                id_personal=self.personal,
                id_personal_servicio=self.reserva.id_personal_servicio,
                fecha=self.reserva.fecha + timedelta(days=indice),
                hora='10:00',
                id_abono=pago,
                modalidad_pago=modalidad,
                precio_acordado=precio,
                estado=estado,
            )
            if grupo in esperadas:
                esperadas[grupo].append(cita)

        response = self.client.get(reverse('vista_administracion'))
        self.assertContains(response, 'Estado de las reservas')
        self.assertContains(response, 'Comparativa de reservas')
        self.assertEqual([fila['cantidad'] for fila in response.context['estados_grafico']], [1, 4, 1])
        self.assertEqual([fila['cantidad'] for fila in response.context['comparativa']], [1, 1, 4, 1, 6])
        agenda = reverse('agendar_cita_admin')
        for grupo, citas in esperadas.items():
            with self.subTest(grupo=grupo):
                self.assertEqual(response.context[grupo], len(citas))
                self.assertContains(response, f'href="{agenda}?pago={grupo}"')
                filtrada = self.client.get(agenda, {'pago': grupo})
                self.assertCountEqual(filtrada.context['reservas'], citas)

        response = self.client.get(agenda, {
            'vista': 'diaria',
            'fecha': self.reserva.fecha.isoformat(),
            'cliente': 'real',
            'servicio': self.reserva.id_personal_servicio.id_servicio_id,
            'profesional': self.personal.pk,
            'estado': 'confirmado',
            'pago': 'sin_pago',
        })
        self.assertEqual(list(response.context['reservas']), [self.reserva])

    def test_admin_agenda_muestra_citas_y_servicios_reales(self):
        response = self.client.get(reverse('agendar_cita_admin'), {'fecha': self.reserva.fecha.isoformat()})

        self.assertContains(response, 'Cliente real')
        self.assertContains(response, 'Servicio real')
        self.assertContains(response, 'Profesional real')
        self.assertContains(response, 'Horarios disponibles')
        self.assertNotContains(response, 'name="horario"')
        self.assertContains(response, 'id="filter-servicio"')
        self.assertContains(response, 'id="filter-profesional"')
        self.assertContains(response, 'id="filter-estado"')
        self.assertNotContains(response, 'Etiquetas')
        self.assertNotContains(response, 'Registrar una cita manualmente')

    def test_agenda_admin_no_incluye_formulario_para_crear_clientes(self):
        response = self.client.get(reverse('agendar_cita_admin'))

        self.assertNotContains(response, 'Registrar una cita manualmente')
        self.assertNotContains(response, 'Nombre del cliente')
        self.assertNotContains(response, 'Cliente real')
        self.assertContains(response, 'Aplica un filtro para ver las citas.')

    def test_agenda_oculta_citas_cuando_los_filtros_estan_vacios(self):
        url = reverse('agendar_cita_admin')
        for vista in ('diaria', 'semanal'):
            with self.subTest(vista=vista):
                response = self.client.get(url, {'vista': vista, 'fecha': '', 'cliente': ' '})
                self.assertEqual(list(response.context['reservas']), [])
                hoy = timezone.localdate()
                inicio = hoy - timedelta(days=hoy.isoweekday() % 7) if vista == 'semanal' else hoy
                self.assertEqual(response.context['disponibilidad'][0]['fecha'], inicio)

    def test_agenda_filtra_profesionales_que_entregan_servicios(self):
        otro_profesional = Personal.objects.create(
            nombre='Profesional alternativo',
            credenciales='Certificación',
            años_experiencia=2,
            id_rol=self.personal.id_rol,
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=otro_profesional,
            id_servicio=self.reserva.id_personal_servicio.id_servicio,
            duracion_aproximada=45,
            precio=20000,
        )
        otra_reserva = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=otro_profesional,
            id_personal_servicio=asignacion,
            fecha=self.reserva.fecha,
            hora='10:00',
        )
        sin_servicios = Personal.objects.create(
            nombre='Profesional sin servicios',
            credenciales='Certificación',
            años_experiencia=1,
            id_rol=self.personal.id_rol,
        )

        response = self.client.get(reverse('agendar_cita_admin'), {
            'profesional': otro_profesional.pk,
        })

        self.assertEqual(list(response.context['reservas']), [otra_reserva])
        self.assertEqual(
            list(response.context['profesionales']),
            [otro_profesional, self.personal],
        )
        self.assertNotContains(response, sin_servicios.nombre)

    def test_agenda_muestra_mensaje_si_el_filtro_es_invalido(self):
        response = self.client.get(reverse('agendar_cita_admin'), {
            'profesional': '999999',
        })

        self.assertContains(
            response,
            'Selecciona un profesional que entregue el servicio elegido.',
        )
        self.assertEqual(list(response.context['reservas']), [])

    def test_agenda_rechaza_filtros_invalidos_sin_resultados_parciales(self):
        agenda = reverse('agendar_cita_admin')
        for filtros in (
            {'fecha': 'invalida'},
            {'profesional': '9' * 5000},
            {'servicio': '9' * 5000},
            {'estado': 'invalido'},
            {'pago': 'invalido'},
        ):
            response = self.client.get(agenda, {'cliente': self.cliente.nombre_c, **filtros})
            self.assertContains(response, 'Corrige los filtros indicados')
            self.assertEqual(list(response.context['reservas']), [])
        response = self.client.get(agenda, {'vista': 'semanal', 'fecha': '9999-12-31'})
        self.assertEqual(response.status_code, 200)

    def test_disponibilidad_y_citas_corresponden_a_la_semana_seleccionada(self):
        hoy = timezone.localdate()
        proximo_domingo = hoy + timedelta(days=7 - hoy.isoweekday() % 7)
        reserva_proxima = Reserva.objects.create(
            id_cliente=self.cliente,
            id_personal=self.personal,
            id_personal_servicio=self.reserva.id_personal_servicio,
            fecha=proximo_domingo,
            hora='10:00',
        )

        response = self.client.get(reverse('agendar_cita_admin'), {
            'vista': 'semanal',
            'fecha': (proximo_domingo + timedelta(days=6)).isoformat(),
        })

        disponibilidad = response.context['disponibilidad']
        self.assertEqual(
            [dia['fecha'] for dia in disponibilidad],
            [proximo_domingo + timedelta(days=offset) for offset in range(7)],
        )
        horarios_domingo = {
            horario['hora'].strftime('%H:%M'): horario['ocupado']
            for horario in disponibilidad[0]['horarios']
        }
        self.assertTrue(horarios_domingo['10:00'])
        self.assertFalse(horarios_domingo['09:00'])
        self.assertEqual(list(response.context['reservas']), [reserva_proxima])

    def test_agenda_pagina_sin_omitir_citas_y_conserva_los_filtros(self):
        Reserva.objects.bulk_create([
            Reserva(
                id_cliente=self.cliente,
                id_personal=self.personal,
                id_personal_servicio=self.reserva.id_personal_servicio,
                fecha=self.reserva.fecha,
                hora=self.reserva.hora,
                estado=self.reserva.estado,
            )
            for _ in range(51)
        ])
        url = reverse('agendar_cita_admin')
        filtros = {'fecha': self.reserva.fecha.isoformat(), 'cliente': 'Cliente real', 'pago': 'sin_pago'}
        primera = self.client.get(url, filtros)
        segunda = self.client.get(url, {**filtros, 'page': 2})
        inicial = primera.context['reservas']
        final = segunda.context['reservas']
        self.assertEqual(inicial.paginator.count, 52)
        self.assertContains(primera, 'class="appointment-item"', count=50)
        self.assertContains(segunda, 'class="appointment-item"', count=2)
        self.assertContains(primera, 'cliente=Cliente+real&amp;pago=sin_pago&amp;page=2#resultados-citas')
        self.assertEqual(
            [reserva.pk for reserva in (*inicial, *final)],
            list(Reserva.objects.order_by('pk').values_list('pk', flat=True)),
        )

    def test_disponibilidad_reconoce_servicios_cortos_y_liberacion_por_cancelacion(self):
        asignacion = self.reserva.id_personal_servicio
        servicio_largo = Servicio.objects.create(nombre_s='Servicio largo', descripcion='Prueba de disponibilidad')
        ServicioPersonal.objects.create(
            id_personal=self.personal, id_servicio=servicio_largo,
            duracion_aproximada=120, precio=25000,
        )
        bloqueada = Reserva.objects.create(
            id_cliente=self.cliente, id_personal=self.personal, id_personal_servicio=asignacion,
            fecha=self.reserva.fecha, hora='11:00', estado='confirmado',
        )
        filtros = {'fecha': self.reserva.fecha.isoformat()}
        url = reverse('agendar_cita_admin')
        respuesta = self.client.get(url, filtros)
        horarios = respuesta.context['disponibilidad'][0]['horarios']
        ocupacion = {item['hora'].strftime('%H:%M'): item['ocupado'] for item in horarios}
        self.assertTrue(ocupacion['09:00'])
        self.assertFalse(ocupacion['10:00'])
        self.assertTrue(ocupacion['11:00'])
        self.assertContains(
            respuesta, '<span class="availability-occupied">11:00 · Ocupado</span>', html=True,
        )

        bloqueada.estado = 'cancelado'
        bloqueada.save(update_fields=['estado'])
        respuesta = self.client.get(url, filtros)
        horarios = respuesta.context['disponibilidad'][0]['horarios']
        ocupacion = {item['hora'].strftime('%H:%M'): item['ocupado'] for item in horarios}
        self.assertFalse(ocupacion['11:00'])
        self.assertNotContains(respuesta, '11:00 · Ocupado')

    def test_disponibilidad_consulta_profesionales_fuera_del_primer_grupo(self):
        rol = self.personal.id_rol
        servicio = self.reserva.id_personal_servicio.id_servicio
        for indice in range(8):
            profesional = Personal.objects.create(
                nombre=f'Profesional de prueba {indice}', credenciales='', años_experiencia=1, id_rol=rol,
            )
            asignacion = ServicioPersonal.objects.create(
                id_personal=profesional, id_servicio=servicio, duracion_aproximada=60, precio=25000,
            )
            if indice < 7:
                Reserva.objects.create(
                    id_cliente=self.cliente, id_personal=profesional, id_personal_servicio=asignacion,
                    fecha=self.reserva.fecha, hora='09:00',
                )
        respuesta = self.client.get(reverse('agendar_cita_admin'), {'fecha': self.reserva.fecha.isoformat()})
        horarios = respuesta.context['disponibilidad'][0]['horarios']
        ocupacion = {item['hora'].strftime('%H:%M'): item['ocupado'] for item in horarios}
        self.assertFalse(ocupacion['09:00'])
        self.assertContains(
            respuesta, '<span class="availability-partial">09:00 · Ocupado para algunos</span>', html=True,
        )

        url = reverse('agendar_cita_admin')
        fecha = self.reserva.fecha.isoformat()
        filtrada = self.client.get(url, {'fecha': fecha, 'profesional': self.personal.pk})
        self.assertContains(filtrada, '<span class="availability-occupied">09:00 · Ocupado</span>', html=True)
        self.assertNotContains(filtrada, '09:00 · Ocupado para algunos')

        otro_servicio = Servicio.objects.create(nombre_s='Servicio exclusivo', descripcion='Prueba de disponibilidad')
        ServicioPersonal.objects.create(
            id_personal=self.personal, id_servicio=otro_servicio, duracion_aproximada=60, precio=25000,
        )
        por_servicio = self.client.get(url, {'fecha': fecha, 'servicio': otro_servicio.pk})
        self.assertContains(por_servicio, '<span class="availability-occupied">09:00 · Ocupado</span>', html=True)

    def test_agenda_busca_semanas_consecutivas_y_cliente_en_todas_las_fechas(self):
        self.cliente.nombre_c = 'Jorge'
        self.cliente.save(update_fields=['nombre_c'])
        fechas = [
            date(2026, 11, 29),
            date(2026, 11, 30),
            date(2026, 12, 4),
            date(2026, 12, 6),
            date(2026, 12, 12),
            date(2026, 12, 13),
        ]
        self.reserva.fecha = fechas[0]
        self.reserva.save(update_fields=['fecha'])
        for fecha in fechas[1:]:
            Reserva.objects.create(
                id_cliente=self.cliente,
                id_personal=self.personal,
                id_personal_servicio=self.reserva.id_personal_servicio,
                fecha=fecha,
                hora='09:00',
                estado='confirmado',
            )
        url = reverse('agendar_cita_admin')
        for filtros, fechas_esperadas in [
            ({'fecha': '2026-11-29'}, fechas[:3]),
            ({'fecha': '2026-12-06'}, fechas[3:5]),
            ({'fecha': '2026-12-09'}, fechas[3:5]),
            ({'cliente': 'jorge', 'fecha': ''}, fechas),
        ]:
            with self.subTest(filtros=filtros):
                response = self.client.get(url, {'vista': 'semanal', **filtros})
                self.assertEqual([reserva.fecha for reserva in response.context['reservas']], fechas_esperadas)

    def test_agenda_busca_por_fecha_o_nombre_y_permite_combinarlos(self):
        self.reserva.fecha -= timedelta(days=30)
        self.reserva.save(update_fields=['fecha'])
        url = reverse('agendar_cita_admin')

        for filtros in [
            {'fecha': self.reserva.fecha.isoformat()},
            {'cliente': 'cliente real'},
            {'fecha': self.reserva.fecha.isoformat(), 'cliente': 'Real'},
            {
                'cliente': 'Real',
                'servicio': self.reserva.id_personal_servicio.id_servicio_id,
                'estado': 'confirmado',
            },
        ]:
            with self.subTest(filtros=filtros):
                response = self.client.get(url, filtros)
                self.assertEqual(list(response.context['reservas']), [self.reserva])

        response = self.client.get(url, {
            'fecha': timezone.localdate().isoformat(),
            'cliente': 'Real',
        })
        self.assertEqual(list(response.context['reservas']), [])

        response = self.client.get(url, {'cliente': 'Real', 'estado': 'cancelado'})
        self.assertEqual(list(response.context['reservas']), [])

    def test_clientes_usa_mismo_formato_de_tarjetas_que_profesionales(self):
        response = self.client.get(reverse('clientes_admin'))

        self.assertContains(response, 'class="services-grid"')
        self.assertContains(response, 'class="admin-card service-item"')
        self.assertContains(response, 'Cliente real')
        self.assertContains(response, '1 reserva')

    def test_busqueda_de_clientes_acepta_telefono(self):
        response = self.client.get(
            reverse('clientes_admin'),
            {'q': '11112222'},
        )

        self.assertContains(response, 'Cliente real')

    def test_dashboard_actualiza_contadores_al_guardar_cancelacion(self):
        self.reserva.estado = 'cancelado'
        self.reserva.save(update_fields=['estado'])

        response = self.client.get(reverse('vista_administracion'))

        self.assertEqual(response.context['canceladas'], 1)
        self.assertEqual(response.context['tasa_cancelacion'], 100.0)
        self.assertEqual(response.context['citas_hoy'], 1)
        graficos = response.context['graficos_demanda']
        self.assertTrue(graficos[1]['hay_datos'])
        self.assertEqual(graficos[1]['filas'][0]['cantidad'], 1)
        self.assertTrue(graficos[3]['hay_datos'])

    def test_notificaciones_muestran_el_estado_de_envio_de_las_citas(self):
        correos.encolar_cita(self.reserva, correos.Evento.RESERVA, inmediato=False)
        response = self.client.get(reverse('notificaciones_admin'))

        self.assertContains(response, 'Reserva creada')
        self.assertContains(response, 'Pendiente')


class AdminLoginRedirectTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username='administradora',
            password='test-password',
            is_staff=True,
        )

    def test_login_admin_redirige_directamente_a_la_agenda(self):
        response = self.client.post(reverse('login'), {
            'nombre': 'ADMINISTRADORA',
            'password': 'test-password',
        })

        self.assertRedirects(response, reverse('agendar_cita_admin'), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse('agendar_cita_admin')), 'Sesión iniciada correctamente.', count=1)
        self.assertTrue(self.client.session.get_expire_at_browser_close())

    def test_equipo_puede_recordar_sesion_durante_14_dias(self):
        respuesta = self.client.post(reverse('login'), {
            'nombre': self.admin.username, 'password': 'test-password', 'recordar_sesion': 'on',
        })
        self.assertRedirects(respuesta, reverse('agendar_cita_admin'))
        self.assertEqual(int(respuesta.cookies['sessionid']['max-age']), 14 * 24 * 60 * 60)
        self.assertFalse(self.client.session.get_expire_at_browser_close())

    def test_login_admin_rechaza_usuario_sin_permisos(self):
        get_user_model().objects.create_user(
            username='cliente',
            password='test-password',
            is_staff=False,
        )

        response = self.client.post(reverse('login'), {
            'nombre': 'cliente',
            'password': 'test-password',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'Nombre de usuario o contraseña incorrectos.',
        )
        self.assertFalse(
            get_user_model().objects.get(username='cliente').is_staff
        )

    def test_login_profesional_sin_permisos_redirige_al_panel(self):
        rol = Rol.objects.create(
            nombre_rol='Estilista',
            descripcion='',
        )
        usuario = get_user_model().objects.create_user(
            username='Profesional',
            password='test-password',
            is_staff=False,
        )
        Personal.objects.create(
            nombre='Profesional',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
            usuario=usuario,
        )

        response = self.client.post(reverse('login'), {
            'nombre': 'profesional',
            'password': 'test-password',
        })

        self.assertRedirects(response, reverse('agendar_cita_admin'))

    @override_settings(AXES_FAILURE_LIMIT=2)
    def test_login_equipo_comparte_el_bloqueo_entre_mayusculas_y_minusculas(self):
        url = reverse('login')
        self.client.post(url, {'nombre': 'ADMINISTRADORA', 'password': 'incorrecta'})
        self.client.post(url, {'nombre': 'Administradora', 'password': 'incorrecta'})
        self.client.post(url, {'nombre': 'administradora', 'password': 'test-password'})
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_profesional_ve_solo_navegacion_del_personal(self):
        rol = Rol.objects.create(
            nombre_rol='Estilista',
            descripcion='',
        )
        usuario = get_user_model().objects.create_user(
            username='Profesional limitado',
            password='test-password',
            is_staff=False,
        )
        Personal.objects.create(
            nombre='Profesional limitado',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
            usuario=usuario,
        )
        self.client.force_login(usuario)

        response = self.client.get(reverse('agendar_cita_admin'))

        self.assertContains(response, 'Agenda')
        self.assertNotContains(response, 'Clientes')
        self.assertNotContains(response, 'Profesionales')
        self.assertNotContains(response, 'Servicios')
        self.assertNotContains(response, 'Etiquetas')
        self.assertNotContains(response, 'Notificaciones')
        self.assertNotContains(response, 'Auditoría')
        self.assertNotContains(response, 'Configuración')

        dashboard = reverse('vista_administracion')
        self.assertNotContains(self.client.get(dashboard), 'Guardar porcentaje')
        self.assertEqual(self.client.post(dashboard, {'porcentaje': 30}).status_code, 403)
        self.assertEqual(ConfiguracionAbono.porcentaje_actual(), 20)

    def test_profesional_solo_ve_sus_reservas_en_la_agenda(self):
        rol = Rol.objects.create(
            nombre_rol='Estilista',
            descripcion='',
        )
        usuario = get_user_model().objects.create_user(
            username='Profesional limitado',
            password='test-password',
            is_staff=False,
        )
        personal = Personal.objects.create(
            nombre='Profesional limitado',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
            usuario=usuario,
        )
        otro_personal = Personal.objects.create(
            nombre='Otro profesional',
            credenciales='',
            años_experiencia=2,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=10000,
        )
        otra_asignacion = ServicioPersonal.objects.create(
            id_personal=otro_personal,
            id_servicio=servicio,
            duracion_aproximada=30,
            precio=10000,
        )
        cliente = Cliente.objects.create(
            nombre_c='Cliente propio',
            telefono='223344',
            correo='propio@example.com',
        )
        otro_cliente = Cliente.objects.create(
            nombre_c='Otro cliente',
            telefono='556677',
            correo='otro@example.com',
        )
        reserva = Reserva.objects.create(
            fecha=timezone.localdate(),
            hora=datetime.strptime('09:00', '%H:%M').time(),
            id_cliente=cliente,
            id_personal=personal,
            id_personal_servicio=asignacion,
        )
        otra_reserva = Reserva.objects.create(
            fecha=timezone.localdate(),
            hora=datetime.strptime('10:00', '%H:%M').time(),
            id_cliente=otro_cliente,
            id_personal=otro_personal,
            id_personal_servicio=otra_asignacion,
        )
        self.client.force_login(usuario)

        response = self.client.get(reverse('agendar_cita_admin'), {'fecha': timezone.localdate().isoformat()})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Cliente propio')
        self.assertNotContains(response, 'Otro cliente')

        own_detail = self.client.get(
            reverse('reserva_detalle', args=[reserva.pk])
        )
        self.assertEqual(own_detail.status_code, 200)

        other_detail = self.client.get(
            reverse('reserva_detalle', args=[otra_reserva.pk])
        )
        self.assertEqual(other_detail.status_code, 403)

        editar_ajena = reverse('reserva_editar', args=[otra_reserva.pk])
        self.assertEqual(self.client.get(editar_ajena).status_code, 403)
        self.assertEqual(self.client.post(editar_ajena, {
            'id_personal_servicio': asignacion.pk,
            'fecha': otra_reserva.fecha.isoformat(),
            'hora': '12:00',
        }).status_code, 403)
        eliminar_ajena = reverse('reserva_eliminar', args=[otra_reserva.pk])
        self.assertEqual(self.client.post(eliminar_ajena).status_code, 403)
        otra_reserva.refresh_from_db()
        self.assertEqual(
            (otra_reserva.id_personal_id, otra_reserva.id_personal_servicio_id, otra_reserva.hora.strftime('%H:%M')),
            (otro_personal.pk, otra_asignacion.pk, '10:00'),
        )

        editar = reverse('reserva_editar', args=[reserva.pk])
        opciones = self.client.get(editar).context['form'].fields['id_personal_servicio'].queryset
        self.assertEqual(list(opciones), [asignacion])
        datos = {'fecha': reserva.fecha.isoformat(), 'hora': '11:00'}
        response = self.client.post(editar, {**datos, 'id_personal_servicio': otra_asignacion.pk})
        self.assertTrue(response.context['form'].has_error('id_personal_servicio'))
        reserva.refresh_from_db()
        self.assertEqual((reserva.id_personal_id, reserva.id_personal_servicio_id), (personal.pk, asignacion.pk))
        self.assertEqual(reserva.hora.strftime('%H:%M'), '09:00')
        self.assertRedirects(
            self.client.post(editar, {**datos, 'id_personal_servicio': asignacion.pk}),
            reverse('reserva_detalle', args=[reserva.pk]),
        )

    def test_profesional_sin_permisos_accede_al_panel_sin_eliminar(self):
        rol = Rol.objects.create(
            nombre_rol='Estilista',
            descripcion='',
        )
        usuario = get_user_model().objects.create_user(
            username='Profesional limitado',
            password='test-password',
            is_staff=False,
        )
        Personal.objects.create(
            nombre='Profesional limitado',
            credenciales='',
            años_experiencia=1,
            id_rol=rol,
            usuario=usuario,
        )
        self.client.force_login(usuario)

        panel = self.client.get(reverse('agendar_cita_admin'))
        self.assertEqual(panel.status_code, 200)
        self.assertContains(panel, 'Agenda')
        self.assertNotContains(panel, 'Clientes')
        self.assertNotContains(panel, 'Profesionales')
        self.assertNotContains(panel, 'Servicios')
        self.assertNotContains(panel, 'Etiquetas')
        self.assertNotContains(panel, 'Notificaciones')
        self.assertNotContains(panel, 'Auditoría')
        self.assertNotContains(panel, 'Configuración')
        self.assertNotContains(panel, 'reserva_eliminar')

        eliminado = self.client.post(reverse('servicio_eliminar', args=[1]))
        self.assertEqual(eliminado.status_code, 403)

    def test_enlace_de_administracion_abre_la_agenda(self):
        response = self.client.get(reverse('home'))

        self.assertContains(
            response,
            f'href="{reverse("acceso")}"',
        )

    def test_portada_publica_muestra_catalogo_experiencia_y_sin_menu(self):
        categoria = CategoriaServicio.objects.create(nombre='Uñas')
        Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado y esmaltado de uñas.',
            categoria=categoria,
        )

        response = self.client.get(reverse('home'))
        header = response.content.partition(b'</header>')[0].decode('utf-8')

        self.assertContains(response, 'Tu momento de cuidado')
        self.assertContains(response, 'hecho con calma')
        self.assertContains(response, 'Manicure')
        self.assertContains(response, 'Cuidado y esmaltado de uñas.')
        self.assertContains(response, 'Uñas')
        self.assertContains(response, 'La experiencia RG')
        self.assertContains(response, 'Todo pensado para que te relajes')
        self.assertIn(b'class="landing-topbar"', response.content)
        self.assertLess(
            response.content.index(b'class="landing-topbar"'),
            response.content.index(b'class="landing-hero"'),
        )
        self.assertNotIn(b'Iniciar sesi\xc3\xb3n</a></footer>', response.content)
        self.assertNotIn('Agendar cita', header)
        self.assertNotIn('Ver citas', header)
        self.assertNotIn('Crear cuenta', header)
        self.assertContains(response, '¿Quieres agendar una cita?')
        self.assertContains(response, f'href="{reverse("agendar_cita")}"')

    def test_acceso_unificado_muestra_el_formulario_del_tipo_elegido(self):
        url = reverse('acceso')
        cliente = self.client.get(url)
        equipo = self.client.get(url, {'tipo': 'equipo'})

        for pagina in (cliente, equipo):
            self.assertContains(pagina, 'Soy cliente')
            self.assertContains(pagina, 'Soy del equipo')
            self.assertContains(pagina, 'aria-current="page"', count=1)

        self.assertContains(cliente, f'action="{reverse("login_cliente")}"')
        self.assertContains(cliente, 'name="telefono"')
        self.assertContains(cliente, 'Agenda una cita y se creará automáticamente.')
        self.assertNotContains(cliente, 'Olvidé mi contraseña')
        self.assertNotContains(cliente, 'name="password"')

        self.assertContains(equipo, f'action="{reverse("login")}"')
        self.assertContains(equipo, 'name="password"')
        self.assertContains(equipo, 'Olvidé mi contraseña')
        self.assertNotContains(equipo, 'name="telefono"')

    def test_dashboard_usa_navegacion_admin_compartida(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse('vista_administracion'))

        self.assertContains(response, 'Dashboard')
        self.assertContains(response, 'Volver al panel de administración')
        self.assertContains(response, 'admin-navbar')
        self.assertContains(response, 'class="is-active" href="/vista_administracion/"')
        self.assertContains(response, 'Agenda')
        self.assertNotContains(response, 'Agendar cita')
        self.assertNotContains(response, 'Ver citas')
        self.assertNotContains(response, 'Iniciar Sesión')
        self.assertNotContains(response, 'Login Administración')

    def test_navegacion_admin_no_muestra_accesos_de_cliente(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse('home'))
        header = response.content.partition(b'</header>')[0].decode('utf-8')

        self.assertNotIn('Login Administración', header)
        self.assertNotIn('Agendar cita', header)
        self.assertNotIn('Ver citas', header)
        self.assertNotIn('Iniciar Sesión', header)
        self.assertNotIn('Vista cliente', header)
        self.assertIn('Cerrar sesión', header)


class ConsultaDjangoTests(TestCase):
    def setUp(self):
        self.clave = 'ClaveDueña!27'
        self.duena = crear_usuario_con_grupo(GRUPO_DUENA, username='Romina', password=self.clave)
        self.confirmar = reverse('confirmar_admin_django')
        self.panel = reverse('consulta_django:index')
        self.clientes = reverse('consulta_django:agenda_cliente_changelist')

    def test_duena_confirma_su_clave_para_consultar_y_la_confirmacion_vence(self):
        ficha = Cliente.objects.create(nombre_c='Cliente de consulta', telefono='+56912345678', correo='consulta@example.invalid')
        self.client.force_login(self.duena)
        self.assertContains(self.client.get(reverse('configuracion_admin')), 'Ver base de datos Django')
        bloqueada = self.client.get(self.clientes, follow=True)
        self.assertContains(bloqueada, 'Confirma tu acceso')
        self.assertNotContains(bloqueada, ficha.nombre_c)
        self.assertContains(self.client.post(self.confirmar, {'password': 'incorrecta'}), 'No se pudo confirmar')
        self.assertEqual(self.client.get(self.clientes).status_code, 302)

        sesion_anterior = self.client.session.session_key
        self.assertRedirects(self.client.post(self.confirmar, {'password': self.clave}), self.panel)
        self.assertNotEqual(self.client.session.session_key, sesion_anterior)
        self.assertContains(self.client.get(self.clientes), ficha.nombre_c)
        self.assertEqual(self.client.get(reverse('admin:login')).status_code, 403)

        editar = reverse('consulta_django:agenda_cliente_change', args=[ficha.pk])
        self.assertContains(self.client.get(editar), ficha.nombre_c)
        self.assertEqual(self.client.post(editar, {'nombre_c': 'Edición directa'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('consulta_django:agenda_cliente_add')).status_code, 403)
        self.assertEqual(Cliente.objects.get(pk=ficha.pk).nombre_c, ficha.nombre_c)
        with patch('agenda.seguridad_acceso.timezone.now', return_value=timezone.now() + timedelta(minutes=16)):
            self.assertEqual(self.client.get(self.clientes).status_code, 302)

    def test_desarrollador_confirma_su_clave_y_administra_datos_de_agenda(self):
        desarrollador = crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='dev-base', password=self.clave)
        self.client.force_login(desarrollador)
        confirmar = f'{self.confirmar}?panel=administracion'
        panel = reverse('admin:index')
        listado = reverse('admin:agenda_categoriaservicio_changelist')
        crear = reverse('admin:agenda_categoriaservicio_add')
        self.assertContains(self.client.get(reverse('configuracion_admin')), 'Administrar base de datos Django')
        self.assertRedirects(self.client.get(crear, follow=True), confirmar)
        self.assertRedirects(self.client.post(confirmar, {'password': self.clave}), panel)
        self.assertContains(self.client.get(panel), reverse('admin:agenda_cliente_changelist'))
        self.assertRedirects(self.client.post(crear, {'nombre': 'Categoría de prueba', 'descripcion': ''}), listado)
        categoria = CategoriaServicio.objects.get(nombre='Categoría de prueba')
        editar = reverse('admin:agenda_categoriaservicio_change', args=[categoria.pk])
        self.assertRedirects(self.client.post(editar, {'nombre': 'Categoría editada', 'descripcion': ''}), listado)
        categoria.refresh_from_db()
        self.assertEqual(categoria.nombre, 'Categoría editada')
        eliminar = reverse('admin:agenda_categoriaservicio_delete', args=[categoria.pk])
        self.assertRedirects(self.client.post(eliminar, {'post': 'yes'}), listado)
        self.assertFalse(CategoriaServicio.objects.filter(pk=categoria.pk).exists())
        self.assertEqual(self.client.get(reverse('admin:auth_user_changelist')).status_code, 403)

    def test_panel_tecnico_tambien_exige_confirmacion_con_csrf(self):
        admin = get_user_model().objects.create_superuser(username='admin-tecnico', password=self.clave)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(admin)
        destino = reverse('admin:index')
        url = f'{self.confirmar}?panel=administracion'

        self.assertRedirects(cliente.get(destino, follow=True), url)
        self.assertEqual(cliente.post(url, {'password': self.clave}).status_code, 403)
        csrf = cliente.cookies['csrftoken'].value
        self.assertRedirects(cliente.post(url, {'password': self.clave, 'csrfmiddlewaretoken': csrf}), destino)
        self.assertEqual(cliente.get(reverse('admin:auth_user_changelist')).status_code, 200)


@override_settings(TEXTBEE_API_KEY='textbee-pruebas', TEXTBEE_LIMITE_DIARIO=45, SMS_MODO_CONSOLA=False)
class ClienteAccountTests(TestCase):
    def setUp(self):
        self.enviar_sms = self.enterContext(patch('agenda.sms._enviar_textbee'))
        self.generador_sms = self.enterContext(patch('agenda.sms.randbelow', return_value=482731))
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        personal = Personal.objects.create(
            nombre='Profesional',
            credenciales='Certificación',
            años_experiencia=3,
            id_rol=rol,
        )
        servicio = Servicio.objects.create(
            nombre_s='Manicure',
            descripcion='Cuidado de uñas',
        )
        self.asignacion = ServicioPersonal.objects.create(
            id_personal=personal,
            id_servicio=servicio,
            duracion_aproximada=45,
            precio=18000,
        )

    def reservar(self, **overrides):
        data = {
            'profesional': self.asignacion.id_personal_id,
            'id_personal_servicio': self.asignacion.pk,
            'nombre_cliente': 'Cliente de prueba',
            'telefono_cliente': '+56912345678',
            'correo_cliente': 'cliente@example.com',
            'fecha': '2027-01-15',
            'hora': '10:00',
        }
        data.update(overrides)
        return self.client.post(reverse('agendar_cita'), data)

    def test_reserva_para_manana_da_un_dia_para_abonar(self):
        hoy = timezone.localdate()
        inicio = timezone.make_aware(datetime.combine(hoy, time(9)))
        fecha = hoy + timedelta(days=1)
        with patch('django.utils.timezone.now', return_value=inicio):
            self.assertRedirects(self.reservar(fecha=fecha.isoformat()), reverse('verificar_codigo'))
            self.assertRedirects(
                self.client.post(reverse('verificar_codigo'), {'codigo': '482731'}), reverse('ver_citas_cliente'),
            )
        reserva = Reserva.objects.get()
        self.assertEqual(reserva.vence_confirmacion, inicio + timedelta(hours=24))
        self.assertContains(self.client.get(reverse('ver_citas_cliente')), reserva.aviso_confirmacion)

    def test_reserva_de_hoy_vence_treinta_minutos_antes(self):
        hoy = timezone.localdate()
        limite = timezone.make_aware(datetime.combine(hoy, time(9, 30)))
        with patch('django.utils.timezone.now', return_value=limite):
            respuesta = self.reservar(fecha=hoy.isoformat())
            self.assertContains(respuesta, 'Elige una hora con más de 30 minutos de anticipación.')
        with patch('django.utils.timezone.now', return_value=limite - timedelta(minutes=1)):
            self.assertRedirects(self.reservar(fecha=hoy.isoformat()), reverse('verificar_codigo'))
            self.assertRedirects(
                self.client.post(reverse('verificar_codigo'), {'codigo': '482731'}), reverse('ver_citas_cliente'),
            )
        self.assertEqual(Reserva.objects.get().vence_confirmacion, limite)

    def test_reserva_vencida_libera_hora_y_bloquea_pago(self):
        fecha = timezone.localdate() + timedelta(days=1)
        self.assertRedirects(self.reservar(fecha=fecha.isoformat()), reverse('verificar_codigo'))
        self.assertRedirects(
            self.client.post(reverse('verificar_codigo'), {'codigo': '482731'}), reverse('ver_citas_cliente'),
        )
        reserva = Reserva.objects.get()
        self.assertGreater(reserva.vence_confirmacion, timezone.now() + timedelta(minutes=29))
        self.assertContains(self.client.get(reverse('ver_citas_cliente')), 'Si vence el plazo, la cita se cancela automáticamente.')
        self.assertIn('Si vence el plazo', CorreoAgenda.objects.get(reserva=reserva, evento=CorreoAgenda.Evento.RESERVA).mensaje)
        Reserva.objects.filter(pk=reserva.pk).update(vence_confirmacion=timezone.now() - timedelta(seconds=1))
        from .forms import horarios_para_servicio
        self.assertIn('10:00', dict(horarios_para_servicio(self.asignacion, fecha)))
        self.client.post(reverse('pagar_cita_cliente'), {'cita': reserva.pk, 'modalidad': 'abono'})
        reserva.refresh_from_db()
        self.assertIsNone(reserva.id_abono_id)
        self.client.get(reverse('ver_citas_cliente'))
        reserva.refresh_from_db()
        self.assertEqual(reserva.estado, 'cancelado')

    def test_reserva_crea_cuenta_cliente_y_deja_sesion_iniciada(self):
        response = self.reservar(telefono_cliente='56 9 1234 5678')
        self.assertRedirects(response, reverse('verificar_codigo'))
        self.assertFalse(Cliente.objects.exists())
        self.assertFalse(Reserva.objects.exists())
        self.assertNotIn('_auth_user_id', self.client.session)
        response = self.client.post(reverse('verificar_codigo'), {'codigo': '482731'})
        cliente = Cliente.objects.get(correo='cliente@example.com')
        user = cliente.usuario
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.assertEqual(cliente.telefono, '+56912345678')
        self.assertFalse(user.has_usable_password())
        self.assertEqual(
            str(self.client.session['_auth_user_id']),
            str(user.pk),
        )
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        self.assertEqual(response.cookies['sessionid']['max-age'], '')
        self.assertEqual(Reserva.objects.get().id_cliente, cliente)
        registro = RegistrosAuditoria.objects.get(reserva_numero=Reserva.objects.get().pk)
        self.assertEqual(registro.cliente_responsable, cliente)
        self.assertIn('Se creó la reserva de Manicure', registro.accion)
        aviso = CorreoAgenda.objects.get(cliente=cliente, evento=CorreoAgenda.Evento.RESERVA)
        for dato in ('Manicure', 'Profesional', '15/01/2027', '10:00', '$18.000,00 CLP'):
            self.assertIn(dato, aviso.mensaje)

    @override_settings(SESSION_COOKIE_AGE=86400)
    def test_primera_reserva_permite_recordar_sesion_al_verificar(self):
        verificar = reverse('verificar_codigo')
        self.assertRedirects(self.reservar(fecha=(timezone.localdate() + timedelta(days=1)).isoformat()), verificar)
        pantalla = self.client.get(verificar)
        self.assertContains(pantalla, 'Mantener mi sesión iniciada')
        self.assertFalse(pantalla.context['form']['recordar_sesion'].value())

        datos = {'recordar_sesion': 'on'}
        CodigoClienteSMS.objects.all().update(ultimo_envio=timezone.now() - timedelta(minutes=1))
        self.generador_sms.return_value = 234567
        respuesta = self.client.post(verificar, {**datos, 'accion': 'reenviar'}, follow=True)
        self.assertTrue(respuesta.context['form']['recordar_sesion'].value())
        self.enviar_sms.assert_called_with('+56912345678', '234567')
        self.assertNotIn('_auth_user_id', self.client.session)

        respuesta = self.client.post(verificar, {**datos, 'codigo': '234567'})
        self.assertRedirects(respuesta, reverse('ver_citas_cliente'))
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(respuesta.cookies['sessionid']['max-age'], 86400)
        self.assertEqual(Reserva.objects.count(), 1)

    def crear_cuenta(self, telefono='+56912345678', username='cliente-acceso', nombre='Cliente de prueba'):
        return Cliente.objects.create(
            nombre_c=nombre, telefono=telefono, correo=f'{username}@example.invalid',
            usuario=get_user_model().objects.create_user(username=username, password=telefono),
        )

    def test_cliente_puede_iniciar_sesion_con_celular_y_codigo(self):
        cliente = self.crear_cuenta(telefono='56 9 1234 5678')
        response = self.client.post(reverse('login_cliente'), {
            'telefono': '+56 9 1234 5678',
        })
        self.assertRedirects(response, reverse('verificar_codigo'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.enviar_sms.assert_called_once_with('+56912345678', '482731')
        respuesta = self.client.post(reverse('verificar_codigo'), {'codigo': '482731'})
        self.assertRedirects(respuesta, reverse('ver_citas_cliente'))
        self.assertEqual(str(self.client.session['_auth_user_id']), str(cliente.usuario_id))
        self.assertTrue(self.client.session.get_expire_at_browser_close())
        self.assertEqual(respuesta.cookies['sessionid']['max-age'], '')
        self.assertEqual(respuesta.cookies['sessionid']['expires'], '')

    @override_settings(SESSION_COOKIE_AGE=86400, SESSION_EXPIRE_AT_BROWSER_CLOSE=True)
    def test_recordar_sesion_persiste_despues_de_verificar_y_se_cierra_al_salir(self):
        cliente = self.crear_cuenta()
        iniciar = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        self.assertContains(self.client.get(iniciar), 'Mantener mi sesión iniciada')
        self.assertRedirects(
            self.client.post(iniciar, {'telefono': cliente.telefono, 'recordar_sesion': 'on'}),
            verificar,
        )
        self.assertNotIn('_auth_user_id', self.client.session)
        respuesta = self.client.post(verificar, {'codigo': '482731'})
        self.assertRedirects(respuesta, reverse('ver_citas_cliente'))
        self.assertFalse(self.client.session.get_expire_at_browser_close())
        self.assertEqual(respuesta.cookies['sessionid']['max-age'], 86400)
        self.assertTrue(respuesta.cookies['sessionid']['expires'])

        reabierto = Client()
        reabierto.cookies['sessionid'] = respuesta.cookies['sessionid'].value
        self.assertEqual(reabierto.get(reverse('ver_citas_cliente')).status_code, 200)
        self.assertRedirects(self.client.post(reverse('logout')), reverse('home'))
        self.assertRedirects(reabierto.get(reverse('ver_citas_cliente')), f'{iniciar}?next={reverse("ver_citas_cliente")}')

    def test_reserva_rechaza_telefonos_sin_prefijo_chileno_o_con_digitos_faltantes(self):
        for telefono in ('+54 9 1234 5678', '+56 9 1234 567', '+56 2 1234 5678'):
            with self.subTest(telefono=telefono):
                response = self.reservar(telefono_cliente=telefono)
                self.assertContains(response, 'Ingresa un celular chileno con el formato')
                self.assertFalse(Reserva.objects.exists())

    def test_reserva_publica_no_inicia_sesion_con_contacto_registrado(self):
        usuario = get_user_model().objects.create_user(username='cliente-anterior', password='56912345678')
        cliente = Cliente.objects.create(
            usuario=usuario,
            nombre_c='Cliente de prueba',
            telefono='56912345678',
            correo='cliente@example.com',
        )
        for datos, mensaje in (
            (
                {'telefono_cliente': '+56 9 1234 5678', 'correo_cliente': 'otro@example.com'},
                'Este teléfono ya está registrado.',
            ),
            (
                {'telefono_cliente': '+56 9 9876 5432', 'correo_cliente': 'CLIENTE@example.com'},
                'Este correo ya está registrado.',
            ),
            (
                {'telefono_cliente': '+56 9 1234 5678', 'correo_cliente': 'CLIENTE@example.com'},
                'Este teléfono ya está registrado.',
            ),
        ):
            with self.subTest(datos=datos):
                response = self.reservar(**datos)
                self.assertContains(response, mensaje)
                self.assertNotIn('_auth_user_id', self.client.session)
                self.assertFalse(Reserva.objects.exists())
                self.assertEqual(Cliente.objects.count(), 1)

        self.client.force_login(usuario)
        response = self.reservar()
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.assertEqual(Reserva.objects.get().id_cliente, cliente)

    def test_base_de_datos_impide_duplicar_contactos_con_otro_formato(self):
        Cliente.objects.create(
            nombre_c='Cuenta ficticia', telefono='56 9 1234 5678', correo='cuenta@example.invalid',
        )
        for telefono, correo in (
            ('+56912345678', 'distinto@example.invalid'),
            ('+56911112222', 'CUENTA@example.invalid'),
        ):
            with self.subTest(telefono=telefono, correo=correo):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Cliente.objects.create(nombre_c='Duplicado', telefono=telefono, correo=correo)
        self.assertEqual(Cliente.objects.count(), 1)

    def test_login_con_nombre_repetido_usa_el_telefono_de_la_cuenta(self):
        self.crear_cuenta()
        cliente = self.crear_cuenta(telefono='+56987654321', username='cliente-duplicado')
        self.assertRedirects(
            self.client.post(reverse('login_cliente'), {'telefono': cliente.telefono}),
            reverse('verificar_codigo'),
        )
        response = self.client.post(reverse('verificar_codigo'), {'codigo': '482731'})
        self.assertRedirects(response, reverse('ver_citas_cliente'))
        self.assertEqual(
            str(self.client.session['_auth_user_id']),
            str(cliente.usuario_id),
        )

    def test_reserva_publica_no_se_apropia_de_perfil_sin_usuario(self):
        cliente = Cliente.objects.create(
            nombre_c='Nombre anterior',
            telefono='111',
            correo='cliente@example.com',
        )

        response = self.reservar()

        cliente.refresh_from_db()
        self.assertContains(response, 'Este correo ya está registrado.')
        self.assertEqual(Cliente.objects.count(), 1)
        self.assertEqual(cliente.nombre_c, 'Nombre anterior')
        self.assertEqual(cliente.telefono, '111')
        self.assertIsNone(cliente.usuario_id)
        self.assertFalse(Reserva.objects.exists())
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_cliente_muestra_errores_en_espanol(self):
        response = self.client.post(reverse('login_cliente'), {'telefono': ''})
        self.assertContains(response, 'Ingresa tu celular.')

    def test_login_cliente_rechaza_la_antigua_contrasena(self):
        self.crear_cuenta()
        response = self.client.post(reverse('login_cliente'), {
            'nombre': 'Cliente de prueba',
            'password': '+56912345678',
        })
        self.assertContains(response, 'Ingresa tu celular.')
        self.assertNotIn('_auth_user_id', self.client.session)
        self.enviar_sms.assert_not_called()

    def test_login_cliente_no_envia_codigos_a_numeros_sin_acceso(self):
        ficha = Cliente.objects.create(
            nombre_c='Ficha sin acceso',
            telefono='+56900001428',
            correo='ficha-sin-acceso@example.invalid',
        )
        url = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        for telefono in (ficha.telefono, '+56900001420'):
            with self.subTest(telefono=telefono):
                self.assertRedirects(self.client.post(url, {'telefono': telefono}), verificar)
                respuesta = self.client.post(verificar, {'codigo': '482731'})
                self.assertContains(respuesta, 'El código es incorrecto')
                self.assertNotIn('_auth_user_id', self.client.session)
        self.enviar_sms.assert_not_called()
        ficha.refresh_from_db()
        self.assertIsNone(ficha.usuario_id)

    def test_codigo_solo_funciona_en_la_sesion_que_lo_solicito_y_una_vez(self):
        cliente = self.crear_cuenta()
        iniciar = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        self.assertRedirects(self.client.post(iniciar, {'telefono': cliente.telefono}), verificar)
        cookie = self.client.cookies['sessionid'].value
        self.assertRedirects(Client().post(verificar, {'codigo': '482731'}), iniciar)
        otro_navegador = Client()
        otro_navegador.cookies['sessionid'] = cookie
        self.assertRedirects(
            self.client.post(verificar, {'codigo': '482731'}), reverse('ver_citas_cliente'),
        )
        self.assertRedirects(otro_navegador.post(verificar, {'codigo': '482731'}), iniciar)
        self.assertNotIn('_auth_user_id', otro_navegador.session)

    def test_codigo_vence_y_el_reenvio_invalida_el_codigo_anterior(self):
        cliente = self.crear_cuenta()
        iniciar = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        self.assertRedirects(self.client.post(iniciar, {'telefono': cliente.telefono}), verificar)
        self.assertContains(self.client.post(verificar, {'accion': 'reenviar'}, follow=True), 'Espera un minuto')
        self.enviar_sms.assert_called_once()

        self.generador_sms.return_value = 234567
        ahora = timezone.now()
        with patch('agenda.sms.timezone.now', return_value=ahora + timedelta(minutes=2, seconds=1)):
            self.assertRedirects(self.client.post(verificar, {'accion': 'reenviar'}), verificar)
            self.assertContains(self.client.post(verificar, {'codigo': '482731'}), 'El código es incorrecto')
        with patch('agenda.sms.timezone.now', return_value=ahora + timedelta(minutes=8)):
            self.assertContains(self.client.post(verificar, {'codigo': '234567'}), 'El código es incorrecto')
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.enviar_sms.call_count, 2)

    def test_cinco_intentos_invalidos_bloquean_el_codigo(self):
        cliente = self.crear_cuenta()
        verificar = reverse('verificar_codigo')
        self.assertRedirects(
            self.client.post(reverse('login_cliente'), {'telefono': cliente.telefono}), verificar,
        )
        for codigo in ('000000', '000001', '000002', '000003', '000004', '482731'):
            self.assertContains(self.client.post(verificar, {'codigo': codigo}), 'El código es incorrecto')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_sms_maneja_fallo_de_envio_y_preserva_la_sesion(self):
        cliente = self.crear_cuenta()
        self.enviar_sms.side_effect = sms.ErrorSMS(sms.ERROR_ENVIO)
        respuesta = self.client.post(reverse('login_cliente'), {'telefono': cliente.telefono})
        self.assertContains(respuesta, sms.ERROR_ENVIO)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(CodigoClienteSMS.objects.get().codigo_hash, '')

    def test_login_sms_exige_csrf_y_rechaza_put(self):
        navegador = Client(enforce_csrf_checks=True)
        iniciar = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        cliente = self.crear_cuenta()
        navegador.get(iniciar)
        self.assertEqual(navegador.post(iniciar, {'telefono': cliente.telefono}).status_code, 403)
        self.assertRedirects(navegador.post(iniciar, {
            'telefono': cliente.telefono, 'csrfmiddlewaretoken': navegador.cookies['csrftoken'].value,
        }), verificar)
        self.assertEqual(navegador.put(
            verificar, HTTP_X_CSRFTOKEN=navegador.cookies['csrftoken'].value,
        ).status_code, 405)
        self.assertEqual(navegador.post(verificar, {'codigo': '482731'}).status_code, 403)
        self.assertRedirects(navegador.post(verificar, {
            'codigo': '482731', 'csrfmiddlewaretoken': navegador.cookies['csrftoken'].value,
        }), reverse('ver_citas_cliente'))

    @override_settings(TEXTBEE_LIMITE_DIARIO=1)
    def test_limite_diario_de_sms_se_comparte_entre_numeros(self):
        primero = self.crear_cuenta()
        segundo = self.crear_cuenta(telefono='+56987654321', username='segundo-cliente')
        iniciar = reverse('login_cliente')
        self.assertRedirects(self.client.post(iniciar, {'telefono': primero.telefono}), reverse('verificar_codigo'))
        self.assertContains(Client().post(iniciar, {'telefono': segundo.telefono}), sms.ERROR_ENVIO)
        self.enviar_sms.assert_called_once_with(primero.telefono, '482731')

    def test_login_retorna_al_enlace_privado_y_descarta_destinos_externos(self):
        cliente = self.crear_cuenta()
        reserva = Reserva.objects.create(
            id_cliente=cliente, id_personal=self.asignacion.id_personal,
            id_personal_servicio=self.asignacion, fecha=timezone.localdate() + timedelta(days=1), hora='10:00',
        )
        login_url = reverse('login_cliente')
        verificar = reverse('verificar_codigo')
        pago_url = reverse('reserva_confirmar_cliente', args=[reserva.pk])
        response = self.client.get(pago_url, follow=True)
        self.assertContains(response, f'name="next" value="{pago_url}"')

        datos = {'telefono': cliente.telefono}
        self.assertRedirects(self.client.post(login_url, {**datos, 'next': pago_url}), verificar)
        response = self.client.post(verificar, {'codigo': '482731'})
        self.assertRedirects(response, pago_url)
        self.client.logout()
        CodigoClienteSMS.objects.all().update(ultimo_envio=timezone.now() - timedelta(minutes=1))
        self.assertRedirects(self.client.post(login_url, {**datos, 'next': '//example.com'}), verificar)
        response = self.client.post(verificar, {'codigo': '482731'})
        self.assertRedirects(response, reverse('ver_citas_cliente'))

    def test_cerrar_sesion_solo_por_post(self):
        self.client.force_login(self.crear_cuenta().usuario)
        logout_url = reverse('logout')
        self.assertEqual(self.client.get(logout_url).status_code, 405)
        self.assertIn('_auth_user_id', self.client.session)
        self.assertRedirects(self.client.post(logout_url), reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_crear_cuenta_manual_redirige_al_login(self):
        response = self.client.get(reverse('registro_cliente'))

        self.assertRedirects(response, reverse('login_cliente'))
        self.assertFalse(Cliente.objects.exists())

    def test_landing_cliente_muestra_saludo_y_solo_requiere_sesion_cliente(self):
        self.assertRedirects(self.reservar(), reverse('verificar_codigo'))
        self.assertRedirects(
            self.client.post(reverse('verificar_codigo'), {'codigo': '482731'}), reverse('ver_citas_cliente'),
        )

        response = self.client.get(reverse('landing_cliente'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Hola, Cliente de prueba')
        self.assertContains(response, 'Próximas citas')
        self.assertContains(response, 'aria-label="Navegación principal"')
        self.assertContains(response, f'href="{reverse("ver_citas_cliente")}"')
        self.assertContains(response, f'href="{reverse("mi_cuenta")}"')
        self.assertContains(response, f'action="{reverse("logout")}"')

    def test_inicio_cliente_muestra_solo_citas_futuras_activas(self):
        hoy = timezone.localdate()
        manana = hoy + timedelta(days=1)
        self.assertRedirects(self.reservar(fecha=manana.isoformat()), reverse('verificar_codigo'))
        self.assertRedirects(
            self.client.post(reverse('verificar_codigo'), {'codigo': '482731'}), reverse('ver_citas_cliente'),
        )
        proxima = Reserva.objects.get()
        reservas = {
            'id_cliente': proxima.id_cliente,
            'id_personal': proxima.id_personal,
            'id_personal_servicio': proxima.id_personal_servicio,
        }
        pasada = Reserva.objects.create(
            **reservas, fecha=hoy - timedelta(days=1), hora='11:00',
        )
        cancelada = Reserva.objects.create(
            **reservas, fecha=manana, hora='11:00', estado='cancelado',
        )

        inicio = self.client.get(reverse('landing_cliente'))
        historial = self.client.get(reverse('ver_citas_cliente'))

        self.assertEqual(list(inicio.context['citas']), [proxima])
        self.assertCountEqual(historial.context['citas'], [pasada, proxima, cancelada])

    def test_landing_cliente_redirige_a_login_si_no_hay_sesion(self):
        response = self.client.get(reverse('landing_cliente'))

        self.assertRedirects(
            response,
            f'{reverse("login_cliente")}?next={reverse("landing_cliente")}',
        )


@override_settings(
    TEXTBEE_API_KEY='api-key-de-prueba', TEXTBEE_DEVICE_ID='dispositivo-de-prueba', TEXTBEE_LIMITE_DIARIO=45,
)
class TextBeeTests(TestCase):
    @override_settings(PRODUCCION=False, DEBUG=True, SMS_MODO_CONSOLA=True, TEXTBEE_API_KEY='')
    @patch('agenda.sms._enviar_textbee')
    @patch('agenda.sms.randbelow', return_value=482731)
    def test_acceso_local_imprime_codigo_y_exige_validarlo(self, generador, proveedor):
        usuario = get_user_model().objects.create_user(username='cliente-consola')
        cliente = Cliente.objects.create(
            nombre_c='Cliente local', telefono='+56912345678', correo='consola@example.invalid', usuario=usuario,
        )
        verificar = reverse('verificar_codigo')
        with patch('builtins.print') as terminal:
            respuesta = self.client.post(reverse('login_cliente'), {'telefono': cliente.telefono})
        terminal.assert_called_once_with(
            '[RG Beauty SMS local] Celular terminado en 5678 · Código 482731', flush=True,
        )
        self.assertRedirects(respuesta, verificar)
        self.assertNotIn('_auth_user_id', self.client.session)
        pantalla = self.client.get(verificar)
        self.assertContains(pantalla, 'Busca el código en la terminal de Django.')
        self.assertNotContains(pantalla, '482731')
        self.assertRedirects(
            self.client.post(verificar, {'codigo': '482731'}), reverse('ver_citas_cliente'),
        )
        proveedor.assert_not_called()

    @override_settings(PRODUCCION=True, DEBUG=True, SMS_MODO_CONSOLA=True)
    @patch('agenda.sms._enviar_textbee')
    @patch('agenda.sms.randbelow', return_value=482731)
    def test_produccion_usa_textbee_aunque_se_pida_el_modo_consola(self, generador, proveedor):
        with patch('builtins.print') as terminal:
            referencia = sms.emitir_codigo('+56912345678')
        terminal.assert_not_called()
        proveedor.assert_called_once_with('+56912345678', '482731')
        self.assertTrue(sms.consumir_codigo('+56912345678', referencia, '482731'))
        self.assertFalse(sms.consumir_codigo('+56912345678', referencia, '482731'))

    @patch('agenda.sms.HTTPSConnection')
    def test_envio_usa_api_key_y_formato_de_textbee(self, transporte):
        conexion = transporte.return_value
        conexion.getresponse.return_value.status = 200
        conexion.getresponse.return_value.read.return_value = b'{"data":{"success":true,"smsBatchId":"prueba"}}'
        sms._enviar_textbee('+56912345678', '012345')
        transporte.assert_called_once_with('api.textbee.dev', timeout=6)
        metodo, ruta, cuerpo, cabeceras = conexion.request.call_args.args
        self.assertEqual((metodo, ruta), ('POST', '/api/v1/gateway/send-sms'))
        self.assertEqual(cabeceras['x-api-key'], 'api-key-de-prueba')
        datos = json.loads(cuerpo)
        self.assertEqual(datos['recipients'], ['+56912345678'])
        self.assertEqual(datos['deviceId'], 'dispositivo-de-prueba')
        self.assertIn('012345', datos['message'])
        conexion.close.assert_called_once()

    @patch('agenda.sms.HTTPSConnection')
    def test_respuesta_rechazada_no_se_considera_enviada(self, transporte):
        conexion = transporte.return_value
        conexion.getresponse.return_value.status = 200
        conexion.getresponse.return_value.read.return_value = b'{"data":{"success":false}}'
        with self.assertRaises(sms.ErrorSMS):
            sms._enviar_textbee('+56912345678', '012345')
        conexion.close.assert_called_once()


class PermisosEquipoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.duena = crear_usuario_con_grupo(GRUPO_DUENA, username='duena-permisos')
        cls.desarrollador = crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='desarrollo-permisos')
        cls.asistente = crear_usuario_con_grupo(GRUPO_ASISTENTES, username='asistente-permisos')
        cls.cargo = Rol.objects.create(nombre_rol='Especialista')
        cls.servicio = Servicio.objects.create(nombre_s='Servicio de prueba')
        cls.fecha = timezone.localdate() + timedelta(days=2)
        cls.ficha = Cliente.objects.create(nombre_c='Cliente de prueba', telefono='+56912345678', correo='cliente@example.invalid')
        cls.asignaciones = []
        for indice in range(2):
            usuario = get_user_model().objects.create_user(username=f'profesional-permisos-{indice}')
            personal = Personal.objects.create(
                usuario=usuario, nombre=f'Profesional {indice}', id_rol=cls.cargo, años_experiencia=1,
            )
            cls.asignaciones.append(ServicioPersonal.objects.create(
                id_personal=personal, id_servicio=cls.servicio, precio=10000, duracion_aproximada=60,
            ))
        cls.reserva = Reserva.objects.create(
            id_cliente=cls.ficha, id_personal=cls.asignaciones[0].id_personal,
            id_personal_servicio=cls.asignaciones[0], fecha=cls.fecha, hora='10:00',
        )

    def test_duena_y_desarrollo_tienen_acceso_completo_al_panel(self):
        for usuario in (self.duena, self.desarrollador):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                for ruta in ('configuracion_admin', 'auditoria_admin', 'profesionales_admin', 'servicios_admin'):
                    self.assertEqual(self.client.get(reverse(ruta)).status_code, 200)

    def test_asistente_gestiona_citas_sin_eliminar_ni_confirmar_pago(self):
        self.client.force_login(self.asistente)
        self.assertContains(self.client.get(reverse('agendar_cita_admin')), 'Nueva cita')
        for ruta in ('configuracion_admin', 'auditoria_admin', 'profesionales_admin', 'servicios_admin', 'mi_disponibilidad'):
            self.assertEqual(self.client.get(reverse(ruta)).status_code, 403)
        self.assertEqual(self.client.post(reverse('descargar_respaldo')).status_code, 403)
        self.assertEqual(self.client.post(reverse('reserva_eliminar', args=[self.reserva.pk])).status_code, 403)
        editar = reverse('reserva_editar', args=[self.reserva.pk])
        datos = {'fecha': self.fecha.isoformat(), 'hora': '11:00', 'id_personal_servicio': self.asignaciones[0].pk}
        self.assertEqual(self.client.post(editar, {**datos, 'estado': 'confirmado'}).status_code, 200)
        self.reserva.refresh_from_db()
        self.assertIsNone(self.reserva.id_abono_id)
        self.assertEqual(self.reserva.estado, 'pendiente')
        self.assertRedirects(
            self.client.post(editar, {**datos, 'estado': 'cancelado'}), reverse('reserva_detalle', args=[self.reserva.pk]),
        )
        self.reserva.refresh_from_db()
        self.assertEqual(self.reserva.estado, 'cancelado')
        registros = RegistrosAuditoria.objects.filter(reserva_numero=self.reserva.pk)
        self.assertEqual(registros.count(), 2)
        self.assertTrue(registros.filter(accion__startswith='Se actualizó el horario de la reserva').exists())
        self.assertEqual(registros.get(accion='Se canceló la reserva.').responsable, self.asistente.get_username())

    def test_asistente_edita_contacto_sin_cambiar_el_numero_de_acceso(self):
        self.client.force_login(self.asistente)
        respuesta = self.client.post(reverse('editar_cliente', args=[self.ficha.pk]), {
            'nombre_c': 'Nombre actualizado', 'correo': 'nuevo@example.invalid', 'telefono': '+56987654321',
        })
        self.assertRedirects(respuesta, reverse('clientes_admin'))
        self.ficha.refresh_from_db()
        self.assertEqual(self.ficha.nombre_c, 'Nombre actualizado')
        self.assertEqual(self.ficha.telefono, '+56912345678')

    @patch('agenda.sms.emitir_codigo')
    def test_asistente_agenda_para_un_cliente_existente(self, emitir):
        self.client.force_login(self.asistente)
        asignacion = self.asignaciones[1]
        self.assertRedirects(self.client.post(reverse('agendar_cita'), {
            'profesional': asignacion.id_personal_id, 'id_personal_servicio': asignacion.pk,
            'fecha': self.fecha.isoformat(), 'hora': '14:00', 'nombre_cliente': self.ficha.nombre_c,
            'telefono_cliente': self.ficha.telefono, 'correo_cliente': self.ficha.correo,
        }), reverse('agendar_cita_admin'))
        self.assertEqual(Reserva.objects.get(id_personal_servicio=asignacion).id_cliente_id, self.ficha.pk)
        self.assertEqual(Cliente.objects.count(), 1)
        emitir.assert_not_called()

    def test_bloqueo_profesional_restringe_solo_su_agenda_y_se_puede_quitar(self):
        propia, ajena = self.asignaciones
        self.client.force_login(propia.id_personal.usuario)
        disponibilidad = reverse('mi_disponibilidad')
        datos = {'fecha': self.fecha.isoformat(), 'tipo': 'horas'}
        self.assertContains(
            self.client.post(disponibilidad, {**datos, 'desde': '10:00', 'hasta': '10:30'}),
            'Ya tienes una cita',
        )
        self.assertRedirects(
            self.client.post(disponibilidad, {**datos, 'desde': '11:00', 'hasta': '12:00', 'personal': ajena.id_personal_id}),
            disponibilidad,
        )
        bloqueo = BloqueoAgenda.objects.get()
        self.assertEqual(bloqueo.personal_id, propia.id_personal_id)
        publico = Client()
        agendar = reverse('agendar_cita')
        def horas(asignacion):
            respuesta = publico.get(agendar, {'horarios': self.fecha.isoformat(), 'servicio': asignacion.pk})
            return dict(respuesta.json()['horarios'])
        self.assertNotIn('11:00', horas(propia))
        self.assertIn('11:00', horas(ajena))
        self.assertContains(self.client.get(reverse('agendar_cita_admin'), {'fecha': self.fecha}), '11:00 · Bloqueado')
        quitar = reverse('quitar_mi_bloqueo', args=[bloqueo.pk])
        publico.force_login(ajena.id_personal.usuario)
        self.assertEqual(publico.post(quitar).status_code, 404)
        publico.logout()
        self.assertRedirects(self.client.post(quitar), disponibilidad)
        self.assertIn('11:00', horas(propia))

    def test_desarrollador_asigna_un_grupo_desde_profesionales(self):
        personal = self.asignaciones[0].id_personal
        editar = reverse('profesionales_editar', args=[personal.pk])
        self.client.force_login(self.desarrollador)
        for url in (reverse('profesional_crear'), editar):
            self.assertContains(self.client.get(url), 'name="nivel_acceso"', count=1)
        self.assertRedirects(
            self.client.post(editar, {
                'nombre': personal.nombre, 'credenciales': 'Equipo', 'años_experiencia': 1,
                'id_rol': self.cargo.pk, 'nivel_acceso': GRUPO_DESARROLLADORES,
            }),
            reverse('profesionales_admin'),
        )
        self.assertTrue(personal.usuario.groups.filter(name=GRUPO_DESARROLLADORES).exists())

    def test_profesional_puede_bloquear_dia_completo_pero_no_un_rango(self):
        propia, ajena = self.asignaciones
        self.client.force_login(propia.id_personal.usuario)
        disponibilidad = reverse('mi_disponibilidad')
        self.assertNotContains(self.client.get(disponibilidad), 'name="fecha_fin"')
        inicio = self.fecha + timedelta(days=1)
        fin = inicio + timedelta(days=2)
        datos = {'fecha': inicio.isoformat(), 'tipo': 'dia'}
        self.assertEqual(self.client.post(disponibilidad, {**datos, 'fecha_fin': fin.isoformat()}).status_code, 403)
        self.assertFalse(BloqueoAgenda.objects.exists())
        self.assertRedirects(self.client.post(disponibilidad, datos), disponibilidad)
        self.assertEqual(BloqueoAgenda.objects.filter(personal=propia.id_personal, dia_id=inicio).count(), 1)
        self.assertFalse(BloqueoAgenda.objects.filter(personal=ajena.id_personal).exists())

    def test_bloqueo_por_rango_requiere_el_grupo_duena(self):
        superusuario = get_user_model().objects.create_superuser(username='admin-sin-grupo-duena')
        destino = reverse('configuracion_admin')
        datos = {
            'fecha': self.fecha.isoformat(), 'fecha_fin': (self.fecha + timedelta(days=1)).isoformat(), 'tipo': 'dia',
        }
        for cuenta in (self.desarrollador, superusuario):
            with self.subTest(cuenta=cuenta.username):
                self.client.force_login(cuenta)
                self.assertNotContains(self.client.get(destino), 'name="fecha_fin"')
                self.assertEqual(self.client.post(destino, datos).status_code, 403)
                self.assertFalse(BloqueoAgenda.objects.exists())

    def test_desarrollador_no_puede_asignar_permisos_de_duena(self):
        personal = self.asignaciones[0].id_personal
        self.client.force_login(self.desarrollador)
        editar = reverse('profesionales_editar', args=[personal.pk])
        self.assertNotContains(self.client.get(editar), f'value="{GRUPO_DUENA}"')
        respuesta = self.client.post(editar, {
            'nombre': personal.nombre, 'credenciales': 'Equipo', 'años_experiencia': 1,
            'id_rol': self.cargo.pk, 'nivel_acceso': GRUPO_DUENA,
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('nivel_acceso', respuesta.context['form'].errors)
        self.assertFalse(personal.usuario.groups.filter(name=GRUPO_DUENA).exists())


@override_settings(PRODUCCION=False, CORREOS_RECORDATORIO_HORAS=24, CORREOS_TAREA_TOKEN='token-pruebas')
class CorreosAgendaTests(TestCase):
    def setUp(self):
        personal = Personal.objects.create(
            nombre='Profesional de correo', años_experiencia=2, id_rol=Rol.objects.create(nombre_rol='Especialista'),
        )
        asignacion = ServicioPersonal.objects.create(
            id_personal=personal, id_servicio=Servicio.objects.create(nombre_s='Manicure'),
            precio=16000, duracion_aproximada=60,
        )
        self.inicio = timezone.localtime().replace(minute=0, second=0, microsecond=0) + timedelta(days=1, hours=2)
        self.reserva = Reserva.objects.create(
            id_cliente=Cliente.objects.create(nombre_c='Cliente', telefono='+56912345678', correo='cliente@example.invalid'),
            id_personal=personal, id_personal_servicio=asignacion, fecha=self.inicio.date(), hora=self.inicio.time(),
        )

    def test_recordatorio_una_vez_dentro_de_24_horas_y_no_para_citas_canceladas(self):
        correos.encolar_cita(self.reserva, correos.Evento.RESERVA, inmediato=False)
        with patch('agenda.correos.timezone.now', return_value=self.inicio - timedelta(hours=25)):
            correos.procesar_correos()
        self.assertFalse(CorreoAgenda.objects.filter(evento=CorreoAgenda.Evento.RECORDATORIO).exists())
        fecha_ejecucion = self.inicio - timedelta(hours=23)
        with patch('agenda.correos.timezone.now', return_value=fecha_ejecucion):
            self.assertEqual(correos.procesar_correos(), 1)
            self.assertEqual(correos.procesar_correos(), 0)
        aviso = CorreoAgenda.objects.get(evento=CorreoAgenda.Evento.RECORDATORIO)
        self.assertEqual(aviso.estado, CorreoAgenda.Estado.ENVIADO)
        self.assertEqual(mail.outbox[-1].to, [self.reserva.id_cliente.correo])
        self.assertIn('Manicure', mail.outbox[-1].body)
        html, tipo_mime = mail.outbox[-1].alternatives[0]
        self.assertEqual(tipo_mime, 'text/html')
        self.assertIn('Detalles de la cita', html)
        self.assertIn('Manicure', html)
        self.assertIn('Ver mis citas', html)

        self.reserva.hora = (self.inicio + timedelta(minutes=20)).time()
        self.reserva.save(update_fields=['hora'])
        self.reserva.estado = 'cancelado'
        self.reserva.save(update_fields=['estado'])
        with patch('agenda.correos.timezone.now', return_value=fecha_ejecucion):
            self.assertEqual(correos.procesar_correos(), 0)
        self.assertEqual(CorreoAgenda.objects.filter(evento=CorreoAgenda.Evento.RECORDATORIO).count(), 1)

    def test_fallo_del_proveedor_conserva_la_notificacion_y_permite_reintentar(self):
        correos.encolar_cita(self.reserva, correos.Evento.RESERVA, inmediato=False)
        correo = CorreoAgenda.objects.get()
        with patch('agenda.correos._enviar', side_effect=TimeoutError):
            self.assertFalse(correos.procesar_correo(correo.pk))
        correo.refresh_from_db()
        self.assertEqual(correo.estado, CorreoAgenda.Estado.PENDIENTE)
        self.assertEqual(correo.intentos, 1)
        CorreoAgenda.objects.filter(pk=correo.pk).update(proximo_intento=timezone.now())
        self.assertTrue(correos.procesar_correo(correo.pk))
        self.assertFalse(correos.procesar_correo(correo.pk))

    def test_procesamiento_programado_requiere_token(self):
        url = reverse('ejecutar_correos_programados')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.client.post(url, HTTP_AUTHORIZATION='Bearer incorrecto').status_code, 403)
        self.assertEqual(self.client.post(url, HTTP_AUTHORIZATION='Bearer token-pruebas').json(), {'enviados': 0})

    @override_settings(PRODUCCION=True, GMAIL_CLIENT_ID='cliente-oauth', GMAIL_CLIENT_SECRET='clave-oauth',
                       GMAIL_REFRESH_TOKEN='token-de-renovacion', GMAIL_REMITENTE='rg@example.invalid')
    @patch('agenda.correos._post_https')
    def test_gmail_renueva_token_y_envia_mensaje_mime_por_https(self, post_https):
        cache.clear()
        self.addCleanup(cache.clear)
        post_https.side_effect = [
            (200, b'{"access_token":"primero","expires_in":3600}'), (401, b''),
            (200, b'{"access_token":"renovado","expires_in":3600}'), (200, b''), (200, b''),
        ]
        clave = uuid4()
        self.assertTrue(correos._enviar('Prueba', 'Confirmación', 'cliente@example.invalid', clave,
                                       evento=CorreoAgenda.Evento.PRUEBA))
        self.assertTrue(correos._enviar('Prueba', 'Confirmación', 'cliente@example.invalid', uuid4(),
                                       evento=CorreoAgenda.Evento.PRUEBA))
        primera, expirada, renovacion, envio, reutilizada = [llamada.args for llamada in post_https.call_args_list]
        self.assertEqual(primera[:2], ('oauth2.googleapis.com', '/token'))
        self.assertEqual(renovacion, primera)
        self.assertIn('grant_type=refresh_token', primera[2])
        self.assertEqual(expirada[3]['Authorization'], 'Bearer primero')
        self.assertEqual(envio[:2], ('gmail.googleapis.com', '/gmail/v1/users/me/messages/send'))
        self.assertEqual(envio[3]['Authorization'], 'Bearer renovado')
        self.assertEqual(reutilizada[3]['Authorization'], 'Bearer renovado')
        mensaje = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(json.loads(envio[2])['raw']))
        self.assertEqual(mensaje['To'], 'cliente@example.invalid')
        self.assertEqual(mensaje['From'], 'RG Beauty <rg@example.invalid>')
        self.assertEqual(mensaje['Message-ID'], f'<{clave}@example.invalid>')
        self.assertEqual(mensaje.get_content_type(), 'multipart/alternative')
        self.assertEqual(mensaje.get_body(preferencelist=('plain',)).get_content().strip(), 'Confirmación')
        html = mensaje.get_body(preferencelist=('html',)).get_content()
        self.assertIn('Confirmación', html)
        self.assertIn(f'cid:logo-{clave}@rg-beauty', html)
        logo, = [parte for parte in mensaje.walk() if parte.get_content_type() == 'image/png']
        self.assertEqual(logo['Content-ID'], f'<logo-{clave}@rg-beauty>')
        self.assertEqual(logo.get_content_disposition(), 'inline')
        self.assertTrue(logo.get_content().startswith(b'\x89PNG'))

    def test_correo_de_abono_destaca_montos_y_escapa_datos_de_la_cita(self):
        servicio = self.reserva.id_personal_servicio.id_servicio
        servicio.nombre_s = 'Manicure <especial>'
        servicio.save(update_fields=['nombre_s'])
        correos.encolar_cita(self.reserva, CorreoAgenda.Evento.ABONO, monto=3200, inmediato=False)
        aviso = CorreoAgenda.objects.get(evento=CorreoAgenda.Evento.ABONO)
        servicio.nombre_s = 'Nombre actualizado'
        servicio.save(update_fields=['nombre_s'])
        self.assertTrue(correos.procesar_correo(aviso.pk))
        html = mail.outbox[-1].alternatives[0][0]
        self.assertIn('Monto pagado', html)
        self.assertIn('$3.200,00 CLP', html)
        self.assertIn('Saldo restante', html)
        self.assertIn('Manicure &lt;especial&gt;', html)
        self.assertNotIn('Nombre actualizado', html)

    @override_settings(PRODUCCION=True, GMAIL_CLIENT_ID='cliente-oauth', GMAIL_CLIENT_SECRET='clave-oauth',
                       GMAIL_REFRESH_TOKEN='token-de-renovacion', GMAIL_REMITENTE='rg@example.invalid')
    @patch('agenda.correos._token_gmail', return_value='token-de-acceso')
    @patch('agenda.correos._post_https', side_effect=TimeoutError)
    def test_reserva_solo_encola_y_el_envio_incierto_no_se_repite(self, post_https, _token_gmail):
        with self.captureOnCommitCallbacks(execute=True):
            correos.encolar_cita(self.reserva, correos.Evento.RESERVA)
        post_https.assert_not_called()
        aviso = CorreoAgenda.objects.get()
        self.assertFalse(correos.procesar_correo(aviso.pk))
        self.assertFalse(correos.procesar_correo(aviso.pk))
        post_https.assert_called_once()
        aviso.refresh_from_db()
        self.assertEqual(aviso.estado, CorreoAgenda.Estado.INCIERTO)

    def test_admin_configura_eventos_minutos_e_historial(self):
        admin = crear_usuario_con_grupo(GRUPO_DUENA, username='admin-correo')
        self.client.force_login(admin)
        url = reverse('configuracion_admin')
        self.assertContains(self.client.get(url), 'Notificaciones por correo')
        respuesta = self.client.post(url, {
            'accion': 'correos', 'activa': 'on', 'eventos': [CorreoAgenda.Evento.RECORDATORIO],
            'anticipacion_recordatorio': 90, 'unidad_recordatorio': 'minutos',
        })
        self.assertRedirects(respuesta, url)
        preferencias = ConfiguracionCorreos.actual()
        self.assertEqual(preferencias.eventos, ['recordatorio'])
        self.assertEqual(preferencias.intervalo_recordatorio, timedelta(minutes=90))
        correos.encolar_cita(self.reserva, correos.Evento.RESERVA)
        self.assertEqual(CorreoAgenda.objects.count(), 0)
        with patch('agenda.correos.timezone.now', return_value=self.inicio - timedelta(minutes=91)):
            self.assertEqual(correos.procesar_correos(), 0)
        with patch('agenda.correos.timezone.now', return_value=self.inicio - timedelta(minutes=89)):
            self.assertEqual(correos.procesar_correos(), 1)
        CorreoAgenda.objects.filter(evento=CorreoAgenda.Evento.RECORDATORIO).update(
            enviado_en=timezone.now() - timedelta(days=1),
        )
        self.assertRedirects(self.client.post(url, {
            'accion': 'correos', 'anticipacion_recordatorio': 6, 'unidad_recordatorio': 'horas',
        }), url)
        self.assertFalse(ConfiguracionCorreos.actual().activa)
        self.assertEqual(ConfiguracionCorreos.actual().intervalo_recordatorio, timedelta(hours=6))
        self.assertRedirects(self.client.post(url, {
            'accion': 'probar_correo', 'destinatario': 'admin@example.invalid',
        }), url)
        self.assertEqual(mail.outbox[-1].to, ['admin@example.invalid'])
        historial = self.client.get(reverse('notificaciones_admin'), {'estado': 'enviado'})
        self.assertContains(historial, 'Correo de prueba')
        self.assertEqual(historial.context['consumo_correos']['enviados'], 1)

    def test_asistente_no_puede_configurar_ni_enviar_pruebas(self):
        self.client.force_login(crear_usuario_con_grupo(GRUPO_ASISTENTES, username='asistente-correo'))
        url = reverse('configuracion_admin')
        self.assertEqual(self.client.post(url, {'accion': 'correos'}).status_code, 403)
        self.assertEqual(self.client.post(url, {'accion': 'probar_correo'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('notificaciones_admin')).status_code, 403)
        self.assertFalse(CorreoAgenda.objects.exists())


@override_settings(PRODUCCION=False)
@override_settings(PRODUCCION=False, CORREOS_URL_PUBLICA='http://testserver')
class ConfirmacionProfesionalTests(TestCase):
    def test_crear_profesional_envia_enlace_de_un_solo_uso_y_lo_lleva_a_su_agenda(self):
        self.client.force_login(crear_usuario_con_grupo(GRUPO_DESARROLLADORES, username='admin-invitacion'))
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('profesional_crear'), {
                'nombre': 'Profesional nuevo', 'credenciales': 'Certificación', 'años_experiencia': 3,
                'id_rol': rol.pk, 'password': 'ClaveInicial!27', 'correo_acceso': 'profesional@example.invalid',
            })
        self.assertRedirects(respuesta, reverse('servicio_crear'), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        aviso = CorreoAgenda.objects.get(evento=CorreoAgenda.Evento.INVITACION)
        self.assertEqual(aviso.estado, CorreoAgenda.Estado.ENVIADO)
        self.assertEqual(mail.outbox[0].to, ['profesional@example.invalid'])
        self.assertEqual(aviso.mensaje, '')
        enlace = next(linea for linea in mail.outbox[0].body.splitlines() if linea.startswith('http'))
        ruta, invitacion = urlsplit(enlace).path, urlsplit(enlace).fragment
        self.assertEqual(ruta, reverse('confirmar_cuenta_profesional'))
        self.assertIn('Confirmar cuenta y entrar', mail.outbox[0].alternatives[0][0])

        navegador = Client(enforce_csrf_checks=True)
        self.assertNotContains(navegador.get(ruta), 'data-acceso-directo')
        self.assertContains(navegador.get(ruta, HTTP_SEC_FETCH_USER='?1'), 'data-acceso-directo')
        self.assertFalse(ConfirmacionProfesional.objects.exists())
        self.assertEqual(navegador.post(ruta, {'invitacion': invitacion}).status_code, 403)
        token_csrf = navegador.cookies['csrftoken'].value
        respuesta = navegador.post(ruta, {'invitacion': invitacion, 'csrfmiddlewaretoken': token_csrf})
        self.assertRedirects(respuesta, reverse('agendar_cita_admin'), fetch_redirect_response=False)
        self.assertEqual(navegador.session['_auth_user_id'], str(aviso.usuario_id))
        self.assertTrue(ConfirmacionProfesional.objects.filter(usuario_id=aviso.usuario_id).exists())
        self.assertEqual(Client().post(ruta, {'invitacion': invitacion}).status_code, 400)

    def test_invitacion_vencida_o_para_un_rol_elevado_no_autentica(self):
        from .invitaciones import token_invitacion

        usuario = get_user_model().objects.create_user(username='vence-invitacion', email='profesional@example.invalid')
        Personal.objects.create(nombre='Profesional', credenciales='Prueba', años_experiencia=1, usuario=usuario,
                                id_rol=Rol.objects.create(nombre_rol='Estilista', descripcion=''))
        with patch.object(token_invitacion, '_now', return_value=datetime.now() - timedelta(hours=2)):
            vencido = token_invitacion.make_token(usuario)
        ruta = reverse('confirmar_cuenta_profesional')
        self.assertEqual(self.client.post(ruta, {'invitacion': f'{usuario.pk}:{vencido}'}).status_code, 400)

        vigente = token_invitacion.make_token(usuario)
        usuario.groups.add(Group.objects.get(name=GRUPO_DESARROLLADORES))
        self.assertEqual(self.client.post(ruta, {'invitacion': f'{usuario.pk}:{vigente}'}).status_code, 400)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertFalse(ConfirmacionProfesional.objects.exists())


class RecuperacionEquipoTests(TestCase):
    def setUp(self):
        self.asistente = crear_usuario_con_grupo(
            GRUPO_ASISTENTES, username='asistente-recuperacion', email='asistente@example.invalid',
            password='ClaveInicial!27',
        )
        self.profesional = get_user_model().objects.create_user(
            username='profesional-recuperacion', email='profesional@example.invalid', password='ClaveInicial!27',
        )
        Personal.objects.create(
            nombre='Profesional', id_rol=Rol.objects.create(nombre_rol='Especialista'),
            años_experiencia=1, usuario=self.profesional,
        )

    def _solicitar(self, usuario):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('recuperar_clave'), {
                'usuario': usuario.username, 'email': usuario.email,
            })
        self.assertRedirects(respuesta, reverse('recuperar_clave_enviada'))

    def test_asistente_puede_recuperar_la_clave_una_sola_vez(self):
        self._solicitar(self.asistente)
        self._solicitar(self.asistente)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.asistente.email])
        enlace = next(linea for linea in mail.outbox[0].body.splitlines() if '/confirmar/' in linea)
        html = mail.outbox[0].alternatives[0][0]
        self.assertIn(f'href="{enlace}"', html)
        self.assertIn('Cambiar contraseña', html)
        self.assertNotIn('Ver mis citas', html)
        ruta = urlsplit(enlace).path
        confirmar = self.client.get(ruta)
        self.assertEqual(confirmar.status_code, 302)
        nueva = 'NuevaClave!82'
        respuesta = self.client.post(confirmar.url, {'new_password1': nueva, 'new_password2': nueva})
        self.assertRedirects(respuesta, reverse('recuperar_clave_completa'))
        self.assertContains(self.client.get(ruta), 'El enlace venció o ya fue usado.')
        self.asistente.refresh_from_db()
        self.assertTrue(self.asistente.check_password(nueva))

    def test_solo_el_equipo_autorizado_recibe_la_recuperacion(self):
        cliente = get_user_model().objects.create_user(
            username='cliente-recuperacion', email='cliente@example.invalid', password='ClaveInicial!27',
        )
        Cliente.objects.create(nombre_c='Cliente', correo=cliente.email, usuario=cliente, telefono='+56912345678')
        self._solicitar(cliente)
        self._solicitar(self.profesional)
        self.assertEqual([mensaje.to for mensaje in mail.outbox], [[self.profesional.email]])


class PasswordRequirementsTests(TestCase):
    def setUp(self):
        self.validator = PasswordRequirementsValidator()

    def test_contrasena_con_todos_los_requisitos_es_valida(self):
        self.validator.validate('Clave!23')

    def test_contrasena_corta_muestra_error_en_espanol(self):
        with self.assertRaises(ValidationError) as error:
            self.validator.validate('Ab!1234')

        self.assertIn('al menos 8 caracteres', str(error.exception))

    def test_contrasena_debe_tener_mayuscula_numero_y_especial(self):
        cases = [
            ('clave!23', 'una mayúscula'),
            ('Clave!ab', 'un número'),
            ('Clave123', 'un carácter especial'),
        ]
        for password, expected_message in cases:
            with self.subTest(password=password):
                with self.assertRaises(ValidationError) as error:
                    self.validator.validate(password)
                self.assertIn(expected_message, str(error.exception))

    def test_formulario_de_profesional_aplica_la_validacion(self):
        rol = Rol.objects.create(nombre_rol='Estilista', descripcion='')
        form = PersonalForm(data={
            'nombre': 'Profesional',
            'credenciales': 'Certificación',
            'años_experiencia': 2,
            'id_rol': rol.pk,
            'password': 'Clave123',
        })

        self.assertFalse(form.is_valid())
        self.assertIn('carácter especial', str(form.errors['password']))
