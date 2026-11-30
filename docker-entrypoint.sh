#!/bin/sh
# Seed the demo database on first start if it is missing (it is
# generated state, not committed — a fresh clone has none), then hand
# over to the API server. An existing database is migrated in place by
# the service on startup, never reseeded, so filed cases survive.
set -e
if [ ! -f "$AGENT_DB_PATH" ]; then
  echo "No database found - seeding one at $AGENT_DB_PATH ..."
  python -m agent_app.db --path "$AGENT_DB_PATH"
fi
exec uvicorn agent_app.api:app --host 0.0.0.0 --port 8000
