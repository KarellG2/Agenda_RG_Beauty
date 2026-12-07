const form = document.querySelector('[data-invitacion-form]');
const invitation = window.location.hash.slice(1);

if (/^[0-9]{1,18}:[a-z0-9]+-[a-f0-9]{32}$/.test(invitation)) {
    window.history.replaceState(null, '', window.location.pathname);
    form.elements.invitacion.value = invitation;
    document.querySelector('[data-invitacion-ayuda]').hidden = true;
    document.querySelector('[data-invitacion-acciones]').hidden = false;
    if (form.hasAttribute('data-acceso-directo')) {
        form.requestSubmit();
    }
}
