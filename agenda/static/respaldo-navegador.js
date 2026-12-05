const panelRespaldo = document.getElementById('respaldo-navegador');
const formularioDescarga = document.getElementById('respaldo-segundo-plano');
const claveRespaldo = `rg-beauty.respaldo.${formularioDescarga.dataset.sesion}`;
const temporizadorRespaldo = document.getElementById('respaldo-temporizador');
const valorRespaldo = document.getElementById('respaldo-intervalo');
const unidadRespaldo = document.getElementById('respaldo-unidad');
const programarRespaldo = document.getElementById('respaldo-programar');
const iniciarRespaldo = document.getElementById('respaldo-iniciar');
const detenerRespaldo = document.getElementById('respaldo-detener');
const seguimientoRespaldo = document.getElementById('respaldo-seguimiento');
const estadoRespaldo = document.getElementById('respaldo-estado');
const cuentaRegresivaRespaldo = document.getElementById('respaldo-cuenta-regresiva');
const tiempoRespaldo = document.getElementById('respaldo-tiempo');

let programacionRespaldo = null;
let avisoRespaldo = '';
let relojRespaldo;
let solicitudRespaldo;

function guardarProgramacionRespaldo() {
    try {
        sessionStorage.setItem(claveRespaldo, JSON.stringify({
            programacion: programacionRespaldo, aviso: avisoRespaldo,
        }));
    } catch {
        // El temporizador puede seguir funcionando en esta página si el navegador bloquea el almacenamiento.
    }
}

function mostrarEstadoRespaldo(mensaje) {
    avisoRespaldo = mensaje;
    if (panelRespaldo) {
        estadoRespaldo.textContent = mensaje;
        seguimientoRespaldo.hidden = !mensaje;
        detenerRespaldo.hidden = !programacionRespaldo;
        iniciarRespaldo.textContent = programacionRespaldo ? 'Aplicar intervalo' : 'Iniciar descargas';
        if (!programacionRespaldo) cuentaRegresivaRespaldo.hidden = true;
    }
}

function liberarRelojRespaldo() {
    window.clearInterval(relojRespaldo);
    solicitudRespaldo?.abort();
    solicitudRespaldo = undefined;
}

function detenerTemporizadorRespaldo(mensaje) {
    liberarRelojRespaldo();
    programacionRespaldo = null;
    mostrarEstadoRespaldo(mensaje);
    guardarProgramacionRespaldo();
}

function recuperarProgramacionRespaldo() {
    try {
        const anterior = JSON.parse(sessionStorage.getItem(claveRespaldo));
        programacionRespaldo = anterior?.programacion || null;
        avisoRespaldo = anterior?.aviso || '';
    } catch {
        // Si la página vuelve desde la caché, sigue disponible la programación en memoria.
    }
    mostrarEstadoRespaldo(avisoRespaldo);
    if (!programacionRespaldo) return;

    if (panelRespaldo) {
        unidadRespaldo.value = programacionRespaldo.unidad;
        valorRespaldo.max = 1440 / Number(unidadRespaldo.value);
        valorRespaldo.value = programacionRespaldo.valor;
    }
    relojRespaldo = window.setInterval(actualizarCuentaRegresivaRespaldo, 1000);
    actualizarCuentaRegresivaRespaldo();
}

async function descargarRespaldoAutomatico() {
    const solicitud = new AbortController();
    solicitudRespaldo = solicitud;
    if (panelRespaldo) cuentaRegresivaRespaldo.hidden = true;
    mostrarEstadoRespaldo('Preparando el respaldo…');

    try {
        const respuesta = await fetch(formularioDescarga.action, {
            method: 'POST',
            body: new FormData(formularioDescarga),
            redirect: 'manual',
            signal: solicitud.signal,
        });
        if (solicitud.signal.aborted) return;
        const tipo = respuesta.headers.get('Content-Type');
        if (respuesta.type === 'opaqueredirect' || respuesta.status === 403) {
            detenerTemporizadorRespaldo('No se pudo iniciar la descarga. Recarga Configuración y comprueba que tu sesión siga iniciada.');
            return;
        }
        if (!respuesta.ok || tipo !== 'application/gzip') {
            throw new Error('El servidor no devolvió un archivo de respaldo.');
        }

        const archivo = await respuesta.blob();
        if (solicitud.signal.aborted) return;

        const disposicion = respuesta.headers.get('Content-Disposition');
        const nombre = disposicion?.match(/filename="?(rg-beauty-respaldo-[\d-]+\.json\.gz)"?/i)?.[1];
        const url = URL.createObjectURL(archivo);
        const enlace = document.createElement('a');
        enlace.href = url;
        enlace.download = nombre || 'rg-beauty-respaldo.json.gz';
        enlace.hidden = true;
        document.body.append(enlace);

        programacionRespaldo.proximo = Date.now() + programacionRespaldo.intervalo;
        mostrarEstadoRespaldo('Respaldo enviado a Descargas.');
        guardarProgramacionRespaldo();
        enlace.click();
        enlace.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 30000);

        solicitudRespaldo = undefined;
        actualizarCuentaRegresivaRespaldo();
    } catch {
        if (!solicitud.signal.aborted) {
            detenerTemporizadorRespaldo('No se pudo descargar el respaldo. Vuelve a iniciar el temporizador.');
        }
    }
}

function actualizarCuentaRegresivaRespaldo() {
    if (!programacionRespaldo || solicitudRespaldo) return;
    const segundos = Math.ceil((programacionRespaldo.proximo - Date.now()) / 1000);
    if (segundos <= 0) {
        descargarRespaldoAutomatico();
        return;
    }
    if (!panelRespaldo) return;

    const horas = Math.floor(segundos / 3600);
    const minutos = Math.floor(segundos / 60) % 60;
    const partes = horas ? [horas, minutos, segundos % 60] : [minutos, segundos % 60];
    tiempoRespaldo.textContent = partes.map((parte) => String(parte).padStart(2, '0')).join(':');
    tiempoRespaldo.dateTime = `PT${segundos}S`;
    cuentaRegresivaRespaldo.hidden = false;
}

temporizadorRespaldo?.addEventListener('submit', (evento) => {
    evento.preventDefault();
    if (!valorRespaldo.checkValidity()) return;

    liberarRelojRespaldo();
    const intervalo = valorRespaldo.valueAsNumber * Number(unidadRespaldo.value) * 60000;
    programacionRespaldo = {
        valor: valorRespaldo.valueAsNumber, unidad: unidadRespaldo.value,
        intervalo, proximo: Date.now() + intervalo,
    };
    mostrarEstadoRespaldo('Descargas automáticas activas.');
    guardarProgramacionRespaldo();
    relojRespaldo = window.setInterval(actualizarCuentaRegresivaRespaldo, 1000);
    actualizarCuentaRegresivaRespaldo();
});

detenerRespaldo?.addEventListener('click', () => {
    detenerTemporizadorRespaldo('Temporizador detenido.');
    (panelRespaldo.hidden ? programarRespaldo : iniciarRespaldo).focus();
});

unidadRespaldo?.addEventListener('change', () => {
    valorRespaldo.max = 1440 / Number(unidadRespaldo.value);
});

programarRespaldo?.addEventListener('click', () => {
    const mostrar = panelRespaldo.hidden;
    panelRespaldo.hidden = !mostrar;
    programarRespaldo.setAttribute('aria-expanded', String(mostrar));
});

if (programarRespaldo) programarRespaldo.hidden = false;

window.addEventListener('pagehide', liberarRelojRespaldo);
window.addEventListener('pageshow', (evento) => {
    if (evento.persisted) recuperarProgramacionRespaldo();
});
document.addEventListener('visibilitychange', () => {
    if (!document.hidden) actualizarCuentaRegresivaRespaldo();
});
recuperarProgramacionRespaldo();
