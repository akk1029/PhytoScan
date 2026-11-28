#!/bin/sh
# Run a command as the app user (uid 1000) inside the container, e.g.
#   sh /app/deploy/as-app.sh flask --app manage make-admin you@example.com
# `docker exec` and `flyctl ssh console` start as root; a database file that
# root creates on the data volume would no longer be writable by the app.
set -e
cd /app
if [ "$(id -u)" = "0" ]; then
    export HOME=/home/app
    exec setpriv --reuid=1000 --regid=1000 --init-groups "$@"
fi
exec "$@"
