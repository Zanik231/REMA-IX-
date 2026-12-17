@echo off
setlocal
pushd "%~dp0" || exit /b 1
call scripts\env.bat
if /I "%~1"=="--apply" (
    "%PY%" -m rema_parser.backup
    if errorlevel 1 goto failed
)
"%PY%" scripts\normalize_addresses.py %*
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
:failed
popd
exit /b 1

