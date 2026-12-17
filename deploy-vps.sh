#!/usr/bin/env bash
# JobPilot AI — one-command deployment on a fresh Ubuntu VPS.
#
#   sudo bash deploy-vps.sh
#
# Env inputs (prompted securely if unset — paste secrets only into the
# prompts on the server itself, never into chat):
#   JOBPILOT_DATA_KEY        from %LOCALAPPDATA%\JobPilotAI\data\cloud-data.key
#                            on your PC (boot-seeds profile/SMTP/CV)
#   CLOUDFLARE_TUNNEL_TOKEN  remotely-managed tunnel token (optional;
#                            blank = no tunnel, app stays localhost-only
#                            until you add one — use ssh -L to reach it)
#   APP_DIR                  default /opt/jobpilot
#   JOBPILOT_CLOUD           default 0 (full interactive app online)
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/jobpilot}"
REPO_URL="${JOBPILOT_REPO_URL:-https://github.com/chelotianempire/jobpilot-ai.git}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root:  sudo bash deploy-vps.sh" >&2
  exit 1
fi

# --- Docker + git ------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker..."
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
fi
if ! command -v git >/dev/null 2>&1; then
  apt-get update && apt-get install -y git
fi

# --- Code --------------------------------------------------------------------
if [ -d "$APP_DIR/.git" ]; then
  echo "Updating existing checkout in $APP_DIR ..."
  git -C "$APP_DIR" pull --ff-only
else
  echo "Cloning JobPilot into $APP_DIR ..."
  mkdir -p "$(dirname "$APP_DIR")"
  git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
mkdir -p data

# --- Secrets (.env, mode 600) --------------------------------------------------
prompt_secret() { # $1=varname $2=prompt -> prints value
  local var="$1" prompt="$2" val=""
  if [ -z "${!var:-}" ] && [ -r /dev/tty ]; then
    read -rsp "$prompt: " val < /dev/tty; echo "" >&2
  fi
  printf '%s' "${!var:-$val}"
}
DATA_KEY="$(prompt_secret JOBPILOT_DATA_KEY 'JOBPILOT_DATA_KEY (blank = empty first-run wizard)')"
# Existing named-tunnel credentials copied to ./cloudflared/ (the .json whose
# filename is the tunnel UUID + cert.pem) take precedence over a token:
# the SAME tunnel/hostname moves to this server, no dashboard changes.
TUNNEL_CREDS="$(ls cloudflared/*.json 2>/dev/null | head -n1 || true)"
TUNNEL_TOKEN=""
if [ -z "$TUNNEL_CREDS" ]; then
  TUNNEL_TOKEN="$(prompt_secret CLOUDFLARE_TUNNEL_TOKEN 'CLOUDFLARE_TUNNEL_TOKEN (blank = skip tunnel)')"
else
  TUNNEL_UUID="$(basename "$TUNNEL_CREDS" .json)"
  HOSTNAME_CFG="$(grep -m1 -E '^[[:space:]]*- hostname:' cloudflared/config.yml 2>/dev/null | awk '{print $3}' || true)"
  echo "Using existing tunnel credentials (tunnel $TUNNEL_UUID${HOSTNAME_CFG:+, hostname $HOSTNAME_CFG})"
  cat > cloudflared/config.yml <<EOF
tunnel: $TUNNEL_UUID
credentials-file: /etc/cloudflared/$TUNNEL_UUID.json
origincert: /etc/cloudflared/cert.pem
ingress:
  - hostname: ${HOSTNAME_CFG:-jobpilot.example.com}
    service: http://jobpilot:8765
  - service: http_status:404
EOF
  cat > docker-compose.override.yml <<EOF
services:
  cloudflared:
    volumes:
      - ./cloudflared:/etc/cloudflared:ro
    command: tunnel --no-autoupdate --config /etc/cloudflared/config.yml run $TUNNEL_UUID
EOF
  echo "Wrote cloudflared/config.yml + docker-compose.override.yml (tunnel-creds mode)"
fi

umask 077
{
  echo "JOBPILOT_CLOUD=${JOBPILOT_CLOUD:-0}"
  echo "TZ=${TZ:-Africa/Nairobi}"
  echo "JOBPILOT_DATA_KEY=$DATA_KEY"
  echo "CLOUDFLARE_TUNNEL_TOKEN=$TUNNEL_TOKEN"
} > .env
chmod 600 .env
echo "Wrote $APP_DIR/.env"

# --- Firewall: SSH only (app is localhost/tunnel-only; nothing else exposed) --
if command -v ufw >/dev/null 2>&1; then
  SSH_PORT="$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || true)"
  SSH_PORT="${SSH_PORT:-22}"
  ufw allow "$SSH_PORT/tcp" >/dev/null || true
  ufw --force enable >/dev/null || true
  echo "Firewall: only SSH port $SSH_PORT open."
fi

# --- Start ---------------------------------------------------------------------
if [ -n "${TUNNEL_CREDS:-}" ] || [ -n "$TUNNEL_TOKEN" ]; then
  docker compose --profile tunnel up -d --build
else
  docker compose up -d --build
fi

echo "Waiting for the app health check..."
for i in $(seq 1 36); do
  if curl -fsS http://127.0.0.1:8765/api/health >/dev/null 2>&1; then
    echo "JobPilot is UP on http://127.0.0.1:8765 (this server)"
    break
  fi
  sleep 5
  if [ "$i" = 36 ]; then
    echo "App did not answer in time — inspect: cd $APP_DIR && docker compose logs -f jobpilot" >&2
    exit 1
  fi
done

cat <<EOF

Next steps:
  1. Reach the app:
       - tunnel: Cloudflare dashboard -> your tunnel -> Public Hostname
         <your-subdomain> -> http://jobpilot:8765  (+ Access policy: your email)
       - or from your PC:  ssh -L 8765:127.0.0.1:8765 <you>@<server>  then
         open http://127.0.0.1:8765
  2. Sign in (your existing password). Verify Settings: SMTP ready, profile present.
  3. ONLY after that works: switch OFF the GitHub Actions schedule so only
     this server executes scans/sends — set repo variable
     JOBPILOT_ACTIONS_SCHEDULE=false (Settings → Secrets and variables →
     Actions → Variables), or pause the workflow on the Cloud Command page.
     Then stop the desktop app/agent on your PC. Never run both executors.
     If you moved an existing named tunnel here: stop the old connector
     (local PC tunnel/app) right after verifying — never run both, or
     requests split between two databases.
  Updates later:  cd $APP_DIR && git pull && docker compose up -d --build
EOF
