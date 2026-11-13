@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0.."
if errorlevel 1 exit /b 1
call scripts\env.bat
if not exist "logs" mkdir "logs"
set "TS="
for /f %%T in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set "TS=%%T"
if not defined TS set "TS=last"
set "LOG=logs\collect_%TS%.log"
echo Сбор объявлений в %DB_NAME%. Лог: %LOG%
"%PY%" -m rema_parser --pages %PAGES% --enrich-descriptions %* > "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 5 -Encoding UTF8"
popd
exit /b %RC%
