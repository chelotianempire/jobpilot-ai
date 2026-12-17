@echo off
title Stop JobPilot AI
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" | Where-Object { $_.CommandLine -like '*main.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('Stopped JobPilot process ' + $_.ProcessId) }"
echo.
echo JobPilot stopped. Your data in the data\ folder is untouched.
pause
