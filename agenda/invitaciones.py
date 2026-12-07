from django.contrib.auth.tokens import PasswordResetTokenGenerator

from .permisos import es_profesional


class TokenInvitacionProfesional(PasswordResetTokenGenerator):
    key_salt = 'agenda.invitaciones.TokenInvitacionProfesional'

    def _make_hash_value(self, usuario, timestamp):
        return f'{usuario.pk}:{timestamp}:{usuario.password}:{usuario.email}'


token_invitacion = TokenInvitacionProfesional()


def puede_confirmar_profesional(usuario):
    return (
        usuario is not None and bool(usuario.email) and es_profesional(usuario)
        and not hasattr(usuario, 'confirmacion_profesional')
    )
