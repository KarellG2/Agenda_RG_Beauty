# Agenda RG Beauty

RG Beauty usa Django 5.2 LTS y MySQL en desarrollo local, y Django 6.1.2 con PostgreSQL en Render.

## Desarrollo local en Windows

Usa Python 3.12 y el servidor MySQL local. Si ya tienes `env` y `.env`, usa esos archivos.

```powershell
py -3.12 -m venv env
.\env\Scripts\python.exe -m pip install -r requirements.txt
```

En una instalación nueva, copia `.env.example` a `.env`. Completa `DJANGO_SECRET_KEY` y las variables `DB_*` con los datos de tu base local. Para generar una clave, ejecuta `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"` dentro del entorno virtual.

```powershell
.\env\Scripts\python.exe manage.py check
.\env\Scripts\python.exe manage.py migrate
.\env\Scripts\python.exe manage.py runserver
```

Para ejecutar la suite, usa `python manage.py test` con un usuario MySQL que pueda crear una base de pruebas separada. Django 5.2 es compatible con MySQL 8.0. `requirements.txt` conserva los controladores de MySQL para desarrollo.

## Render Free

1. Sube los cambios revisados a `main` en GitHub.
2. En Render, abre **New → Blueprint**, conecta el repositorio y elige `main`.
3. Verifica que la propuesta incluya un **Web Service Free** y **PostgreSQL Free**, ambos en Virginia, y aplica el Blueprint.
4. Sigue la instalación, la publicación de archivos estáticos y las migraciones en **Deploys**. Cuando termine, abre la URL `onrender.com` que muestra el servicio.

El Blueprint genera `DJANGO_SECRET_KEY` y asigna la URL interna de PostgreSQL a `DATABASE_URL`. Define además `DJANGO_ENV=production`, `PYTHON_VERSION=3.12.16` y `MERCADO_PAGO_ACTIVO=false`. Render proporciona `RENDER_EXTERNAL_HOSTNAME` y `PORT`.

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
- Ejecuta `python manage.py cargar_demo` para agregar profesionales, servicios y citas ficticias con distintos estados y pagos. El comando registra la carga y puede ejecutarse de nuevo en la misma base sin duplicarla. Para mostrar el portal cliente busca a **Lucía Arroyo** en el apartado **Clientes** del panel administrativo. El teléfono ficticio generado durante la carga es su contraseña.
- Render Free suspende el servicio tras un periodo sin tráfico y su base de datos gratuita vence a los 30 días. Guarda un respaldo con `pg_dump` y la URL externa antes del vencimiento. Mantén los archivos de respaldo y las credenciales fuera del repositorio.
