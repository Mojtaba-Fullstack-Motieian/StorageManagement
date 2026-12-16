@echo off
setlocal
cd /d "%~dp0"
docker compose --env-file .env.docker down
if errorlevel 1 pause
