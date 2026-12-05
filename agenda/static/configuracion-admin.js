const tipoBloqueo = document.getElementById('id_tipo');
const horasBloqueo = document.getElementById('configuracion-horas');
const rango = document.getElementById('configuracion-rango');
const opciones = document.getElementById('configuracion-opciones');

function actualizarHorasBloqueo() {
    const usaHoras = tipoBloqueo.value === 'horas';
    horasBloqueo.hidden = !usaHoras;
    for (const campo of horasBloqueo.querySelectorAll('input')) {
        campo.disabled = !usaHoras;
        campo.required = usaHoras;
    }
}

tipoBloqueo.addEventListener('change', actualizarHorasBloqueo);
actualizarHorasBloqueo();

opciones.addEventListener('invalid', () => { opciones.open = true; }, true);

if (rango) {
    const fechaInicio = document.getElementById('id_fecha');
    const fechaFin = document.getElementById('id_fecha_fin');
    const camposFecha = document.getElementById('configuracion-fechas');
    const campoFechaFin = document.getElementById('configuracion-fecha-fin');
    const etiquetaFechaInicio = camposFecha.querySelector('label[for="id_fecha"]');

    function actualizarFechaFin() {
        fechaFin.min = fechaInicio.value || fechaInicio.min;
    }

    function actualizarRango() {
        campoFechaFin.hidden = !rango.checked;
        fechaFin.disabled = !rango.checked;
        fechaFin.required = rango.checked;
        camposFecha.classList.toggle('configuracion-fecha-unica', !rango.checked);
        etiquetaFechaInicio.textContent = rango.checked ? 'Fecha de inicio' : 'Fecha';
    }

    fechaInicio.addEventListener('change', actualizarFechaFin);
    rango.addEventListener('change', actualizarRango);
    rango.checked = Boolean(fechaFin.value) || fechaFin.getAttribute('aria-invalid') === 'true';
    document.getElementById('configuracion-rango-control').hidden = false;
    actualizarFechaFin();
    actualizarRango();
}
