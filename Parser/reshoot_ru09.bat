@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
call scripts\env.bat
"%PY%" -u -m rema_parser.reshoot_ru09
set "RC=%ERRORLEVEL%"
popd
if not "%~1"=="--no-pause" pause
exit /b %RC%
