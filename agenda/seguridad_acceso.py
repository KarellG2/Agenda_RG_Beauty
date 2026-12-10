from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from .permisos import GRUPO_DESARROLLADORES, es_duena, grupo_acceso


_SESION_DJANGO = 'confirmacion_panel_django'
_VIGENCIA_CONFIRMACION = timedelta(minutes=15)


def nombre_login_equipo(nombre):
    candidatos = list(get_user_model().objects.filter(username__iexact=nombre).values_list('username', flat=True))
    if nombre in candidatos:
        return nombre
    coincidencias = [candidato for candidato in candidatos if candidato.casefold() == nombre.casefold()]
    if len(coincidencias) == 1:
        return coincidencias[0]
    return nombre


def puede_administrar_django(usuario):
    return usuario.is_authenticated and usuario.is_active and (
        (usuario.is_staff and usuario.is_superuser) or grupo_acceso(usuario) == GRUPO_DESARROLLADORES
    )


def puede_consultar_django(usuario):
    return puede_administrar_django(usuario) or es_duena(usuario)


def confirmar_sesion_django(request):
    request.session.cycle_key()
    request.session[_SESION_DJANGO] = {
        'usuario': str(request.user.pk),
        'vence': (timezone.now() + _VIGENCIA_CONFIRMACION).timestamp(),
    }


def sesion_django_vigente(request):
    confirmacion = request.session.get(_SESION_DJANGO, {})
    return (
        confirmacion.get('usuario') == str(request.user.pk)
        and confirmacion.get('vence', 0) > timezone.now().timestamp()
    )
