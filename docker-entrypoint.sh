#!/bin/sh
set -e

echo "==> Applying pending migrations..."
alembic upgrade head

echo "==> Starting the API..."
exec uvicorn aceso.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips "*"
