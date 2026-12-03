from agenda.models import Personal, RegistrosAuditoria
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
