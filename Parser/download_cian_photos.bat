@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
"%PY%" -u -m rema_parser.cian_photos %*
set "CIAN_PHOTOS_RC=%ERRORLEVEL%"
if "%~1"=="" pause
popd & exit /b %CIAN_PHOTOS_RC%
