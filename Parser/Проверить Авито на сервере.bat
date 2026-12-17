@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
if /i not "%COMPUTERNAME%"=="WIN-APT0GVM5S60" (
    echo Откройте этот файл на удалённом рабочем столе WIN-APT0GVM5S60.
    pause
    exit /b 2
)
pushd "C:\Program Files\REMAParser" || exit /b 2
set "PLAYWRIGHT_BROWSERS_PATH=%CD%\runtime\browsers"
set "REMA_LOG_DIR=C:\SharedFiles\REMA\Parser\logs"
if exist "service_host.py" (
    "%CD%\runtime\Python\python.exe" -I -B -X utf8 -u service_host.py --avito-login
) else (
    "%CD%\runtime\Python\python.exe" -B -X utf8 -u -m rema_parser.avito_service_login
)
set "RC=%ERRORLEVEL%"
popd
pause
exit /b %RC%
