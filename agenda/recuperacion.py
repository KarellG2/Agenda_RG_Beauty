from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.views import PasswordResetConfirmView, PasswordResetView
from django.db import transaction
from django.urls import reverse_lazy

from .correos import encolar_recuperacion, puede_recuperar_clave


class SolicitarRecuperacionForm(PasswordResetForm):
    usuario = forms.CharField(label='Nombre de usuario', max_length=150, widget=forms.TextInput(
        attrs={'autocomplete': 'username'},
    ))
    email = forms.EmailField(label='Correo de recuperación', max_length=254)
    field_order = ['usuario', 'email']

    def save(self, **kwargs):
        nombre = self.cleaned_data['usuario'].casefold()
        for usuario in self.get_users(self.cleaned_data['email']):
            if usuario.get_username().casefold() == nombre and puede_recuperar_clave(usuario):
                encolar_recuperacion(usuario)


class SolicitarRecuperacion(PasswordResetView):
    form_class = SolicitarRecuperacionForm
    template_name = 'recuperar_clave.html'
    success_url = reverse_lazy('recuperar_clave_enviada')


class ConfirmarRecuperacion(PasswordResetConfirmView):
    template_name = 'recuperar_clave_confirmar.html'
    success_url = reverse_lazy('recuperar_clave_completa')

    def dispatch(self, request, *args, **kwargs):
        if request.method == 'POST':
            with transaction.atomic():
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)

    def get_user(self, uidb64):
        usuario = super().get_user(uidb64)
        if usuario and self.request.method == 'POST':
            usuario = get_user_model().objects.select_for_update().filter(pk=usuario.pk).first()
        if usuario and puede_recuperar_clave(usuario):
            return usuario
        return None
