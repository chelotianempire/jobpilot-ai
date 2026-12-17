@echo off
title JobPilot Cloud Data Seed
cd /d "%~dp0"
REM Encrypts this PC's data (profile, CV vault, email/AI settings, reports)
REM into data.enc and pushes it to the `cloud-data` branch, so the scheduled
REM GitHub Actions runs (every 30 min) use YOUR real data while this PC is off.
REM Run again any time after changing settings/profile here. Needs gh + git.
REM Source: the installed app's data folder when present (that's where the
REM app you actually use stores SMTP/profile), else this project's data\.
if exist "%LOCALAPPDATA%\JobPilotAI\data\jobpilot.db" (
  echo Seeding from installed app data: %LOCALAPPDATA%\JobPilotAI\data
  python tools\cloud_data.py seed --data "%LOCALAPPDATA%\JobPilotAI\data" --dispatch
) else (
  echo Seeding from project data: %cd%\data
  python tools\cloud_data.py seed --dispatch
)
echo.
echo Done. The scheduled cloud run will pick this data up within 30 minutes
echo (a run was just dispatched now - watch it with: gh run watch )
pause
