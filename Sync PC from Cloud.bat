@echo off
title JobPilot Sync PC from Cloud
cd /d "%~dp0"
REM Pulls the latest cloud-run data (sent applications, replies, reports)
REM from the encrypted cloud-data bundle back into this PC's data folder,
REM so you never overwrite newer cloud progress when you next seed.
REM Quit the JobPilot app first. A timestamped backup is made automatically.
REM Source data: the installed app's folder when present, else .\data.
if exist "%LOCALAPPDATA%\JobPilotAI\data\jobpilot.db" (
  python tools\local_pull.py --data "%LOCALAPPDATA%\JobPilotAI\data"
) else (
  python tools\local_pull.py --data data
)
echo.
echo Done. The local agent stays paused - the scheduled cloud runs are the executor.
pause
