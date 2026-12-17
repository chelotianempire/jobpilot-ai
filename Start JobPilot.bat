@echo off
title JobPilot AI
cd /d "%~dp0"
REM Fast start: pythonw = no console window; the agent keeps running in the
REM background even after you close the browser. Double-clicking again just
REM re-opens the UI (single-instance in main.py).
where pythonw >nul 2>&1
if %errorlevel%==0 (
  start "" pythonw main.py
) else (
  start "" python main.py
)
timeout /t 1 /nobreak >nul
start "" http://127.0.0.1:8765/
exit
