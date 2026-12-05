#!/usr/bin/env bash
set -euo pipefail

if [[ "${RENDER:-}" != "true" && "${DJANGO_ENV:-}" != "production" ]]; then
    echo "El build requiere el entorno de producción de Django." >&2
    exit 1
fi

python -m pip install -r requirements-render.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
