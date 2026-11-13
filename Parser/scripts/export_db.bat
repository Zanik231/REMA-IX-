@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0.."
if errorlevel 1 exit /b 1
call "%~dp0env.bat"
"%PY%" -m rema_parser.postgres_export %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
