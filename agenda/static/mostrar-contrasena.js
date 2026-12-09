for (const button of document.querySelectorAll('[data-password-toggle]')) {
    const field = document.getElementById(button.getAttribute('aria-controls'));
    if (!field) continue;

    button.hidden = false;
    button.setAttribute('aria-label', 'Mostrar contraseña');
    button.addEventListener('click', () => {
        const visible = field.type === 'password';
        field.type = visible ? 'text' : 'password';
        button.textContent = visible ? 'Ocultar' : 'Mostrar';
        button.setAttribute('aria-label', `${button.textContent} contraseña`);
    });
}
