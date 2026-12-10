# Agenda RG Beauty

RG Beauty usa Django 5.2 LTS y MySQL en desarrollo local, y Django 6.1.2 con PostgreSQL en Render.

## Desarrollo local en Windows

Usa Python 3.12 y el servidor MySQL local. Si ya tienes `env` y `.env`, usa esos archivos.

```powershell
py -3.12 -m venv env
.\env\Scripts\python.exe -m pip install -r requirements.txt
```

En una instalación nueva, copia `.env.example` a `.env`. Completa `DJANGO_SECRET_KEY` y las variables `DB_*` con los datos de tu base local. Para generar una clave, ejecuta `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"` dentro del entorno virtual.

Inicia MySQL 8.0 y ejecuta el archivo completo [`schema_agenda.sql`](schema_agenda.sql) desde MySQL Workbench con una cuenta que pueda crear bases de datos. El archivo instala `sistema_reservas` con sus tablas, relaciones y metadatos iniciales de Django.

Si `sistema_reservas` ya existe, elige un nombre libre y úsalo en `CREATE DATABASE`, `USE` y en la variable `DB_NAME` de `.env`. Para actualizar una instalación después de incorporar nuevas migraciones, ejecuta `manage.py migrate`.

```powershell
.\env\Scripts\python.exe manage.py check
.\env\Scripts\python.exe manage.py runserver
```

Para ejecutar la suite, usa `python manage.py test` con un usuario MySQL que pueda crear una base de pruebas separada. Django 5.2 es compatible con MySQL 8.0. `requirements.txt` conserva los controladores de MySQL para desarrollo.

## Render Free

1. Sube los cambios revisados a `main` en GitHub.
2. En Render, abre **New → Blueprint**, conecta el repositorio y elige `main`.
3. Verifica que la propuesta incluya un **Web Service Free** y **PostgreSQL Free**, ambos en Virginia, y aplica el Blueprint.
4. Sigue la instalación, la publicación de archivos estáticos y las migraciones en **Deploys**. Cuando termine, abre la URL `onrender.com` que muestra el servicio.

El Blueprint genera `DJANGO_SECRET_KEY` y asigna la URL interna de PostgreSQL a `DATABASE_URL`. Define además `DJANGO_ENV=production` y `PYTHON_VERSION=3.12.16`. Render proporciona `RENDER_EXTERNAL_HOSTNAME` y `PORT`. La aplicación usa `MERCADO_PAGO_ACTIVO=false` de forma predeterminada. Gestiona ese valor desde **Environment** del servicio de Render.

Para crear los servicios manualmente, selecciona planes **Free** en la misma región y asigna las mismas variables. Obtén `DATABASE_URL` de **PostgreSQL → Connect → Internal Database URL** y genera una clave exclusiva del servicio para `DJANGO_SECRET_KEY`.

| Campo | Valor |
| --- | --- |
| Build Command | `bash build.sh` |
| Start Command | `python -m gunicorn rg_beauty.wsgi:application --bind "0.0.0.0:$PORT" --workers 1 --threads 2` |

El build instala `requirements-render.txt`, que fija Django 6.1.2 e incluye Gunicorn, WhiteNoise y el controlador PostgreSQL. Ambos entornos utilizan las dependencias comunes de `requirements-base.txt`.

Los estáticos de la aplicación se recopilan con `collectstatic` y WhiteNoise los sirve en producción. Render termina HTTPS y Django limita el host y los orígenes CSRF al dominio del servicio. Axes usa la dirección de conexión, junto con el usuario, para aplicar el bloqueo de intentos.

## Verificación previa y respaldos

- Ejecuta `manage.py check --deploy` con las variables de producción y `manage.py makemigrations --check --dry-run`.
- Ejecuta las migraciones y las pruebas con una base PostgreSQL aislada antes de cargar datos de demostración. El esquema se crea desde las migraciones de Django.
- Desde un entorno de Python separado con `requirements-render.txt`, configura temporalmente `DJANGO_ENV=production`, `DJANGO_SECRET_KEY`, `RENDER_EXTERNAL_HOSTNAME` y `DATABASE_URL` con la **External Database URL** y TLS. Limita el acceso externo de PostgreSQL a tu IP mientras lo usas. Confirma que apunta a la base de Render antes de crear datos.
- Después de migrar, ejecuta `python manage.py createsuperuser` para crear el primer administrador con una contraseña ingresada de forma interactiva.
- Ejecuta `python manage.py cargar_demo` para agregar profesionales, servicios y citas ficticias con distintos estados y pagos. El comando registra la carga y puede ejecutarse de nuevo en la misma base sin duplicarla. Para probar el acceso de cliente usa un número de prueba que pueda recibir SMS.

### Acceso de clientes por SMS

Vincula un Android con SIM a tu cuenta de TextBee y prueba el envío a un número autorizado. Configura `TEXTBEE_API_KEY` en **Environment** del servicio web de Render. El servidor usa el dispositivo predeterminado de TextBee. Puedes seleccionar otro con `TEXTBEE_DEVICE_ID`. El teléfono debe estar conectado y con permiso de envío de SMS. [Guía de TextBee](https://textbee.dev/docs/getting-started)

El código verifica el acceso de clientes, la primera reserva y el cambio de celular desde **Mi cuenta**. Dura cinco minutos y admite hasta cinco intentos. El reenvío tiene una pausa de un minuto y un máximo de cinco envíos por celular por hora. `TEXTBEE_LIMITE_DIARIO` permite ajustar el límite global de solicitudes de envío, que comienza en 45 por día. Las pruebas de Django simulan TextBee.

Para probar manualmente en VS Code, usa cuentas ficticias y configura `DJANGO_DEBUG=True` y `SMS_MODO_CONSOLA=True` en tu `.env` local. Inicia o reinicia `python manage.py runserver`. Al solicitar el código, búscalo en la terminal donde corre Django e ingrésalo en la página. Render usa TextBee con `TEXTBEE_API_KEY` y la opción de consola se desactiva en producción.

### Permisos del equipo

Los grupos **Dueña** y **Desarrolladores** tienen acceso completo al panel de RG Beauty, incluida Configuración, Auditoría y respaldos. Pueden asignar el nivel de acceso desde **Profesionales → Editar → Permisos en el sistema**. El superusuario también puede asignarlo desde **Usuarios → Grupos** en la administración de Django. Usa las cuentas individuales de Alonso, Sofía y Karell en el grupo **Desarrolladores**.

Los **Asistentes** pueden gestionar reservas y actualizar datos de contacto, con el número de acceso por SMS reservado a la cuenta del cliente y a los grupos con acceso completo. El personal con el permiso anterior de administración, sin grupo asignado, tiene acceso de asistente hasta recibir su nuevo grupo. Cada profesional ve su agenda y puede bloquear o liberar sus propias horas desde **Mi disponibilidad**.

Asigna a Romina el grupo **Dueña** para habilitar **Bloquear varios días** en Configuración. Los profesionales crean bloqueos de un día completo o de algunas horas de un mismo día en **Mi disponibilidad**.

### Correos y recuperación de contraseña

En **Configuración → Notificaciones por correo**, activa los avisos, selecciona los eventos y fija la anticipación del recordatorio. **Ver historial** permite filtrar por estado. El consumo diario cuenta los envíos aceptados por el servicio desde la medianoche de Chile, incluidas las pruebas y recuperaciones. Los recordatorios corresponden a citas futuras creadas o reagendadas desde RG Beauty. La anticipación inicial es de 24 horas.

En local, el contenido de los correos aparece en la terminal de Django. Puedes ejecutar `python manage.py procesar_correos` para comprobar recordatorios y reintentos. Configura el **Correo de recuperación** desde **Profesionales → Editar** para cada profesional o asistente. Podrán solicitar un enlace desde **Olvidé mi contraseña**. La casilla **Mantener mi sesión iniciada** ofrece 14 días de persistencia para clientes y equipo.

#### Gmail API en Render

1. Crea una cuenta Gmail exclusiva de RG Beauty. Habilita **Gmail API** en un proyecto de Google Cloud y configura el consentimiento OAuth y un cliente OAuth. Autoriza con la cuenta remitente, usando el alcance `https://www.googleapis.com/auth/gmail.send` y acceso `offline` para obtener el token de actualización. Si usas OAuth Playground, registra `https://developers.google.com/oauthplayground` como URI de redirección y usa tus propias credenciales OAuth. [OAuth 2.0 de Google](https://developers.google.com/identity/protocols/oauth2/web-server#offline) · [OAuth Playground](https://developers.google.com/oauthplayground/)
2. En **Environment** del servicio web, guarda `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` y `GMAIL_REMITENTE` (la dirección Gmail que autorizó el acceso). Guarda las credenciales fuera del repositorio. Usa `CORREOS_URL_PUBLICA` si el enlace de recuperación debe apuntar a un dominio HTTPS distinto del dominio principal de Render. La aplicación obtiene y renueva el token de acceso por HTTPS. [Método de envío de Gmail](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send)
3. Para uso continuo, revisa el estado de publicación de la aplicación OAuth. Los tokens de actualización de una aplicación externa en **Testing** con este alcance caducan a los siete días. Después del despliegue, usa **Enviar correo de prueba** con una dirección que controles y confirma la llegada. [Caducidad de tokens de Google](https://developers.google.com/identity/protocols/oauth2#expiration)

#### Recordatorios y envíos pendientes

1. Genera un valor aleatorio para `CORREOS_TAREA_TOKEN` y guárdalo en **Environment** de Render. Después del despliegue, crea un trabajo en Cron-job.org con el método **POST**, URL `https://<tu-servicio>.onrender.com/tareas/correos/` y cabecera `Authorization: Bearer <CORREOS_TAREA_TOKEN>`. Usa el mismo valor en ambos servicios. [Configuración de trabajos en Cron-job.org](https://docs.cron-job.org/rest-api.html)
2. Programa la tarea cada cinco minutos y verifica que el historial de ejecución muestre HTTP 200. La respuesta incluye `enviados`, el número de correos aceptados en esa ejecución. La hora real de envío depende del intervalo del trabajo y de la cola pendiente.
3. Los rechazos transitorios confirmados se reintentan con espera progresiva. Un envío cuyo resultado quedó incierto aparece como **Por revisar** para evitar reenviarlo automáticamente. Consulta el historial y la carpeta **Enviados** del remitente. Un fallo del proveedor queda en los registros de correo mientras la reserva o el pago ya guardado sigue disponible.

- Render Free suspende el servicio tras un periodo sin tráfico y su base de datos gratuita vence a los 30 días. Guarda un respaldo con `pg_dump` y la URL externa antes del vencimiento. Mantén los archivos de respaldo y las credenciales fuera del repositorio.

### Respaldo desde el panel

Entra como superusuario y ve a **Configuración → Respaldo de datos → Descargar respaldo**. El archivo `.json.gz` contiene clientes, reservas, bloqueos de agenda, pagos, servicios, profesionales, auditoría y cuentas con los hashes de sus contraseñas. Guárdalo en un lugar privado. Las sesiones y el historial de intentos de inicio de sesión se excluyen.

Para recuperar los datos, configura una base de destino vacía con la misma versión del proyecto. Ejecuta estos comandos en orden.

```powershell
python manage.py migrate
python manage.py loaddata "ruta/al/rg-beauty-respaldo-AAAAMMDD-HHMMSS.json.gz"
```

Las migraciones recrean el esquema. Configura por separado las variables de entorno de la instalación y entra con una cuenta del respaldo.

### Programar respaldos desde Configuración

En **Configuración → Respaldo de datos → Programar**, una cuenta superusuaria puede elegir un intervalo en minutos u horas y pulsar **Iniciar descargas**. El primer archivo se descarga al terminar la cuenta regresiva. El temporizador continúa al cambiar de sección en la misma pestaña mientras RG Beauty siga abierto y la sesión esté iniciada. Para detenerlo, vuelve a Configuración y pulsa **Detener**. Si el navegador solicita permiso para descargar varios archivos, concédelo solo a RG Beauty.

### Programación de respaldos en el servidor

En **Configuración → Respaldo de datos**, una cuenta superusuaria puede activar o pausar la programación, elegir un intervalo de 1 a 168 horas y descargar las copias que ya se guardaron. El panel indica si el servidor está revisando la programación y si hubo un error. El botón de descarga manual sigue disponible mientras se conecta el almacenamiento automático.

En Render, configura un bucket S3 privado independiente de PostgreSQL. Mantén el acceso público desactivado y usa una credencial limitada a ese bucket. Agrega estas variables al servicio web y a la tarea programada mediante un grupo de entorno privado.

| Variable | Valor |
| --- | --- |
| `RG_RESPALDOS_BUCKET` | Nombre del bucket privado |
| `RG_RESPALDOS_ACCESS_KEY` | Identificador de la credencial |
| `RG_RESPALDOS_SECRET_KEY` | Secreto de la credencial |
| `RG_RESPALDOS_REGION` | Región del proveedor (`auto` para Cloudflare R2) |
| `RG_RESPALDOS_ENDPOINT` | URL HTTPS del endpoint para proveedores S3 compatibles, como R2 |

Despliega primero el servicio web para aplicar las migraciones. Luego crea un **Cron Job** en Render con el mismo repositorio, rama `main` y región que PostgreSQL. Render cobra un mínimo de USD 1 al mes por cada Cron Job. El Blueprint del repositorio conserva el plan actual y el Cron Job se crea por separado. [Precios de Cron Jobs](https://render.com/docs/cronjobs#compute-plans-and-billing)

| Campo del Cron Job | Valor |
| --- | --- |
| Build Command | `python -m pip install -r requirements-render.txt` |
| Command | `timeout 30m python manage.py ejecutar_respaldos_programados` |
| Schedule | `*/15 * * * *` |

En el Cron Job, agrega además `DJANGO_ENV=production`, `PYTHON_VERSION` con el mismo valor del servicio web, un `DJANGO_SECRET_KEY` generado para la tarea, `RENDER_EXTERNAL_HOSTNAME` con el dominio del servicio web y `DATABASE_URL` con la URL **interna** de PostgreSQL. Vincula el mismo grupo de entorno del bucket. Una vez desplegado, ejecuta **Trigger Run** y comprueba el estado en Configuración.

El Cron Job verifica cada 15 minutos si corresponde una copia. El intervalo lo decide Romina en RG Beauty. La lista de descargas se guarda en la base, y los archivos quedan en el bucket bajo el prefijo `rg-beauty/`. Si se pierde la base, se pueden recuperar directamente desde el bucket. La restauración arranca con la programación pausada hasta que se configure en el entorno nuevo.

### Respaldo automático de Render desde Windows

Usa PowerShell desde la carpeta del proyecto. Si falta `env\render-admin`, prepara el entorno de mantenimiento.

```powershell
py -3.12 -m venv .\env\render-admin
.\env\render-admin\Scripts\python.exe -m pip install -r requirements-render.txt
```

Copia la **External Database URL** de PostgreSQL desde Render y ejecuta el instalador. Guardará la primera copia y, si funciona la conexión, programará la siguiente. La URL queda cifrada con DPAPI para tu usuario de Windows.

```powershell
.\programar-respaldo.ps1 -CadaHoras 12 -DesdePortapapeles
```

Para programar cada 30 minutos, usa `.\programar-respaldo.ps1 -CadaMinutos 30 -DesdePortapapeles`. Si la credencial ya está guardada, puedes cambiar la frecuencia con `-CadaMinutos 30` o `-CadaHoras 12` usando el mismo instalador.

Las copias se guardan en `%LOCALAPPDATA%\RGBeauty\Respaldos`. La tarea **RG Beauty - Respaldo Render** se ejecuta mientras tu sesión de Windows está iniciada. Si rotas la credencial, copia la URL nueva y agrega `-DesdePortapapeles`. Para generar una copia adicional sin cambiar la programación, usa `.\programar-respaldo.ps1 -Ejecutar`.
