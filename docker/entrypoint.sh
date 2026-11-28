#!/bin/sh
set -eu

# One migration runner per container start. The API becomes healthy before the
# worker starts (compose depends_on healthcheck), so upgrade never races.
/app/.venv/bin/python -m alembic upgrade head

exec "$@"
