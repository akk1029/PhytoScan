#!/bin/sh
# Container start: weights, then database migrations, then the server.
# Any failing step stops the container, so a broken deploy never serves.
set -e

# Started as root (Fly.io mounts its data volume owned by root): give the app
# user its data folders, then continue as that user, never as root.
if [ "$(id -u)" = "0" ]; then
    for dir in "$DATA_DIR" "$PHOTO_DIR"; do
        if [ -n "$dir" ]; then
            mkdir -p "$dir"
            chown -R app:app "$dir"
        fi
    done
    export HOME=/home/app
    exec setpriv --reuid=1000 --regid=1000 --init-groups sh "$0" "$@"
fi

python scripts/fetch_weights.py
flask --app manage db upgrade
exec gunicorn -c deploy/gunicorn.conf.py wsgi:app
