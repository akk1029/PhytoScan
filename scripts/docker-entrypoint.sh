#!/bin/sh
# Container start: weights, then database migrations, then the server.
# Any failing step stops the container, so a broken deploy never serves.
set -e

python scripts/fetch_weights.py
flask --app manage db upgrade
exec gunicorn -c gunicorn.conf.py wsgi:app
