const formulario = document.querySelector('[data-horarios]');
const fecha = formulario.elements.fecha;
const hora = formulario.elements.hora;
const servicio = formulario.elements.namedItem('id_personal_servicio');
const profesional = formulario.elements.namedItem('profesional');
const estado = formulario.querySelector('#estado-horarios');
const guardar = formulario.querySelector('button[type="submit"]');
let consulta;

async function actualizarHorarios(conservarHora = false) {
    consulta?.abort();
    const solicitud = new AbortController();
    consulta = solicitud;

    const valorAnterior = conservarHora ? hora.value : '';
    hora.replaceChildren(new Option('Selecciona una hora', ''));
    hora.disabled = true;
    guardar.disabled = true;
    estado.textContent = '';
    if (!fecha.value || (servicio && !servicio.value)) {
        estado.textContent = servicio ? 'Elige un servicio y una fecha para ver los horarios.' : '';
        return;
    }

    estado.textContent = 'Buscando horarios disponibles…';
    const url = new URL(window.location.href);
    url.searchParams.set('horarios', fecha.value);
    if (servicio) url.searchParams.set('servicio', servicio.value);
    try {
        const respuesta = await fetch(url, {signal: solicitud.signal});
        if (!respuesta.ok) throw new Error();
        const {horarios} = await respuesta.json();
        if (solicitud.signal.aborted) return;
        for (const [valor, etiqueta] of horarios) {
            hora.add(new Option(etiqueta, valor, false, valor === valorAnterior));
        }
        hora.disabled = horarios.length === 0;
        guardar.disabled = horarios.length === 0;
        estado.textContent = horarios.length ? '' : 'No hay horarios disponibles para esta fecha.';
    } catch {
        if (!solicitud.signal.aborted) {
            estado.textContent = 'No se pudieron cargar los horarios. Vuelve a elegir la fecha.';
        }
    }
}

fecha.addEventListener('change', () => actualizarHorarios());
servicio?.addEventListener('change', () => actualizarHorarios());
profesional?.addEventListener('change', () => actualizarHorarios());
actualizarHorarios(true);
