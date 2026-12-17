@echo off
title JobPilot AI - Cloudflare Tunnel
cd /d "%~dp0"
REM Exposes the locally running JobPilot (127.0.0.1:8765) at a temporary
REM public https://*.trycloudflare.com URL — no port forwarding needed.
REM Make sure JobPilot is running first (Start JobPilot.bat).
REM For a stable custom URL, create a Named Tunnel in the Cloudflare
REM dashboard instead and point it at http://localhost:8765 (see README).
set "CF="
if exist "%~dp0tools\cloudflared.exe" set "CF=%~dp0tools\cloudflared.exe"
if not defined CF (
  where cloudflared >nul 2>&1 && set "CF=cloudflared"
)
if not defined CF (
  echo cloudflared is not installed.
  echo Install it with:  winget install --id Cloudflare.cloudflared
  echo ...or download from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
  pause
  exit /b 1
)
echo Starting Cloudflare Tunnel to http://127.0.0.1:8765 ...
echo Keep this window open. Press Ctrl+C to stop.
"%CF%" tunnel --url http://127.0.0.1:8765 --no-autoupdate
pause
