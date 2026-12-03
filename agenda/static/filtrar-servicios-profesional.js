const formularioReserva = document.querySelector('[data-filtro-profesional]');

if (formularioReserva) {
    const profesional = formularioReserva.elements.profesional;
    const servicio = formularioReserva.elements.id_personal_servicio;
    const opcionesServicio = Array.from(servicio.options).filter(
        opcion => opcion.value,
    );

    function filtrarServicios() {
        opcionesServicio.forEach(opcion => {
            const disponible = (
                !profesional.value
                || opcion.dataset.profesional === profesional.value
            );
            opcion.hidden = !disponible;
            opcion.disabled = !disponible;
        });

        const opcionSeleccionada = servicio.selectedOptions[0];
        if (opcionSeleccionada && opcionSeleccionada.disabled) {
            servicio.value = '';
        }
    }

    profesional.addEventListener('change', filtrarServicios);
    filtrarServicios();
}
