const tipoBloqueo = document.getElementById('id_tipo');
const horasBloqueo = document.getElementById('configuracion-horas');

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
