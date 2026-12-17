#!/bin/sh
# Live-server entrypoint: seed the data volume from the encrypted cloud
# bundle when (and only when) the volume has no database yet. This is how
# a fresh Docker/PaaS deploy starts with YOUR profile/SMTP/CV instead of an
# empty wizard — no manual file copying onto the server needed.
set -e
if [ ! -f /app/data/jobpilot.db ] && [ -n "$JOBPILOT_DATA_KEY" ]; then
  REPO="${JOBPILOT_CLOUD_REPO:-chelotianempire/jobpilot-ai}"
  echo "[entrypoint] empty data volume — restoring encrypted cloud bundle from $REPO@cloud-data ..."
  if curl -fsSL -o /tmp/data.enc "https://raw.githubusercontent.com/$REPO/cloud-data/data.enc" \
     && python tools/cloud_data.py unpack --in /tmp/data.enc --data /app/data; then
    echo "[entrypoint] cloud data restored OK"
  else
    echo "[entrypoint] WARNING: bundle restore failed — starting with empty data (run the setup wizard, or seed the volume manually)" >&2
  fi
fi
exec "$@"
