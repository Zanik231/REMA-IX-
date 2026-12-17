@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 exit /b 1
set "PY="
if /i "%COMPUTERNAME%"=="WIN-APT0GVM5S60" if exist "C:\Program Files\REMAParser\runtime\Python\python.exe" (
    if exist "C:\Program Files\REMAParser\rema_parser\cian_service_login.py" (
        cd /d "C:\Program Files\REMAParser" || (popd & exit /b 1)
    )
    set "PY=C:\Program Files\REMAParser\runtime\Python\python.exe"
    set "PLAYWRIGHT_BROWSERS_PATH=C:\Program Files\REMAParser\runtime\browsers"
)
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY set "PY=python"
set "CHECK="
if /i "%~1"=="--check" set "CHECK=--check"
if /i "%~1"=="--check-server" set "CHECK=--check-server"
if /i "%~1"=="--resume" set "CHECK=--resume"
if /i "%COMPUTERNAME%"=="WIN-APT0GVM5S60" if exist "C:\Program Files\REMAParser\service_host.py" (
    "%PY%" -I -B -X utf8 -u "C:\Program Files\REMAParser\service_host.py" --cian-login %CHECK%
    goto done
)
"%PY%" -B -X utf8 -u -m rema_parser.cian_service_login %CHECK%
:done
set "RC=%ERRORLEVEL%"
popd
if "%~1"=="" pause
exit /b %RC%
