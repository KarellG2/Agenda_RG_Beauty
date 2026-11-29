const selectorCita = document.querySelector('.pago-selector');
if (selectorCita) {
    const cita = selectorCita.querySelector('select');
    selectorCita.querySelector('button').hidden = true;
    cita.addEventListener('change', () => {
        if (cita.value) {
            selectorCita.requestSubmit();
        }
    });
}

const formularioPago = document.querySelector('#pago-cita-form');
if (formularioPago) {
    const importe = document.querySelector('#importe-actual');
    formularioPago.addEventListener('change', (evento) => {
        if (evento.target.name === 'modalidad') {
            importe.textContent = evento.target.dataset.importe;
        }
    });
}
