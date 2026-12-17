#!/bin/sh
# Live-server entrypoint: seed the data volume from the encrypted cloud
# bundle when (and only when) the volume has no database yet. This is how
# a fresh Docker/PaaS deploy starts with YOUR profile/SMTP/CV instead of an
# empty wizard — no manual file copying onto the server needed.
# Then drop privileges: the app itself runs as the unprivileged `app` user.
set -e
DATA_DIR="${JOBPILOT_DATA_DIR:-/app/data}"
mkdir -p "$DATA_DIR"
if [ ! -f "$DATA_DIR/jobpilot.db" ] && [ -n "$JOBPILOT_DATA_KEY" ]; then
  REPO="${JOBPILOT_CLOUD_REPO:-chelotianempire/jobpilot-ai}"
  echo "[entrypoint] empty data volume — restoring encrypted cloud bundle from $REPO@cloud-data ..."
  if curl -fsSL -o /tmp/data.enc "https://raw.githubusercontent.com/$REPO/cloud-data/data.enc" \
     && python tools/cloud_data.py unpack --in /tmp/data.enc --data "$DATA_DIR"; then
    echo "[entrypoint] cloud data restored OK"
  else
    echo "[entrypoint] WARNING: bundle restore failed — starting with empty data (run the setup wizard, or seed the volume manually)" >&2
  fi
fi
# Drop to the unprivileged app user when started as root (normal Docker).
# Fall back to running as-is if already unprivileged / gosu unavailable.
if [ "$(id -u)" = "0" ] && command -v gosu >/dev/null 2>&1; then
  chown -R app:app "$DATA_DIR" 2>/dev/null || true
  exec gosu app "$@"
fi
exec "$@"
