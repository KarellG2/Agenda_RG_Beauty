GRUPO_DUENA = 'Dueña'
GRUPO_DESARROLLADORES = 'Desarrolladores'
GRUPO_ASISTENTES = 'Asistentes'
GRUPOS_ACCESO = (GRUPO_DUENA, GRUPO_DESARROLLADORES, GRUPO_ASISTENTES)


def grupo_acceso(usuario):
    if not usuario.is_authenticated or not usuario.is_active:
        return ''
    if usuario.is_superuser:
        return GRUPO_DUENA
    if not hasattr(usuario, '_grupo_acceso_rg'):
        grupos = {grupo.name for grupo in usuario.groups.all()}
        usuario._grupo_acceso_rg = next((nombre for nombre in GRUPOS_ACCESO if nombre in grupos), '')
        if not usuario._grupo_acceso_rg and usuario.is_staff:
            usuario._grupo_acceso_rg = GRUPO_ASISTENTES
    return usuario._grupo_acceso_rg


def es_admin(usuario):
    return grupo_acceso(usuario) in (GRUPO_DUENA, GRUPO_DESARROLLADORES)


def es_duena(usuario):
    return (
        usuario.is_authenticated and usuario.is_active
        and any(grupo.name == GRUPO_DUENA for grupo in usuario.groups.all())
    )


def puede_asignar_duena(usuario):
    return usuario.is_superuser or es_duena(usuario)


def puede_gestionar_citas(usuario):
    return bool(grupo_acceso(usuario))


def es_profesional(usuario):
    return (
        usuario.is_authenticated and usuario.is_active
        and not puede_gestionar_citas(usuario) and hasattr(usuario, 'personal')
    )


def es_personal(usuario):
    return puede_gestionar_citas(usuario) or es_profesional(usuario)


def contexto_acceso(request):
    usuario = request.user
    return {
        'acceso_admin': es_admin(usuario),
        'acceso_gestion': puede_gestionar_citas(usuario),
        'acceso_profesional': es_profesional(usuario),
        'acceso_personal': es_personal(usuario),
    }
