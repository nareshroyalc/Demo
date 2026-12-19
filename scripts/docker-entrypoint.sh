#!/bin/sh
# Insight Hub container entrypoint.
# Render mounts the persistent disk (DATA_DIR, e.g. /var/data) owned by root at runtime. When started as root, make
# DATA_DIR writable for the unprivileged "app" user, then drop privileges: the server itself never runs as root.
set -e
DIR="${DATA_DIR:-/app/data}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DIR"
  chown -R app:app "$DIR" 2>/dev/null || echo "entrypoint: could not chown $DIR" >&2
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
