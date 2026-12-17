@echo off
rem Internal helper: caller uses SETLOCAL; working directory becomes project root.
if /i not "%~1"=="--service" cd /d "%~dp0.."
if not exist "config\rema_config.bat" if not exist "config\rema_config.example.bat" exit /b 1
if exist "config\rema_config.bat" (call "config\rema_config.bat") else (call "config\rema_config.example.bat")
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY set "PY=python"
if not defined DB_PASSWORD set "DB_PASSWORD=%REMA_DB_PASSWORD%"
if not defined DB_PASSWORD set "DB_PASSWORD=%PGPASSWORD%"
set "REMA_DB_NAME=%DB_NAME%"
set "REMA_DB_USER=%DB_USER%"
set "REMA_DB_HOST=%DB_HOST%"
set "REMA_DB_PORT=%DB_PORT%"
set "REMA_DB_PASSWORD=%DB_PASSWORD%"
set "PYTHONIOENCODING=utf-8"
set "PGCLIENTENCODING=UTF8"
exit /b 0
