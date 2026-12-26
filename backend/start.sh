#!/bin/bash
# A failed migration must stop the boot, not serve requests against a wrong schema
set -e

echo "🟡 Running Alembic migrations..."
alembic upgrade head

echo "🟢 Starting FastAPI server..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
