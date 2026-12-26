#!/bin/bash
# A failed migration must stop the boot, not serve requests against a wrong schema
set -e

# On Fly the release_command migrates. Migrating here too would stop an older image from booting
# after a rollback, because it does not know the newer revision.
if [ -z "$FLY_APP_NAME" ]; then
  echo "🟡 Running Alembic migrations..."
  alembic upgrade head
fi

echo "🟢 Starting FastAPI server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
