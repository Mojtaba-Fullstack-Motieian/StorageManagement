#!/bin/sh
set -eu

: "${DATABASE_URL:?DATABASE_URL is required}"

echo "Waiting for PostgreSQL ..."
python - <<'PY'
import os
import sys
import time

import psycopg

url = os.environ["DATABASE_URL"]
deadline = time.monotonic() + 90
while True:
    try:
        with psycopg.connect(url, connect_timeout=5):
            break
    except Exception as exc:  # noqa: BLE001
        if time.monotonic() > deadline:
            print(f"Database is not reachable: {exc}", file=sys.stderr)
            sys.exit(1)
        time.sleep(2)
print("Database is ready.")
PY

echo "Applying migrations ..."
python manage.py migrate --noinput

if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
    echo "Ensuring superuser ${DJANGO_SUPERUSER_USERNAME} ..."
    python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
User = get_user_model()
username = os.environ['DJANGO_SUPERUSER_USERNAME']
if User.objects.filter(username=username).exists():
    print('superuser already exists')
else:
    User.objects.create_superuser(
        username,
        os.environ.get('DJANGO_SUPERUSER_EMAIL', ''),
        os.environ['DJANGO_SUPERUSER_PASSWORD'],
    )
    print('superuser created')
"
fi

if [ "${DJANGO_SEED_DEMO:-0}" = "1" ]; then
    echo "Seeding demo data ..."
    python manage.py seed_demo_data
fi

exec "$@"
