@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\docker-up.ps1" %*
if errorlevel 1 pause
