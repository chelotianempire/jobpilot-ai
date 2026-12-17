@echo off
title JobPilot Cloud Data Seed
cd /d "%~dp0"
REM Encrypts this PC's data\ (profile, CV vault, email/AI settings, reports)
REM into data.enc and pushes it to the `cloud-data` branch, so the scheduled
REM GitHub Actions runs (every 30 min) use YOUR real data while this PC is off.
REM Run again any time after changing settings/profile here. Needs gh + git.
python tools\cloud_data.py seed --dispatch
echo.
echo Done. The scheduled cloud run will pick this data up within 30 minutes
echo (a run was just dispatched now - watch it with: gh run watch )
pause
