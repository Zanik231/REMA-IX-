@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 exit /b 1
call "Вход в Циан для службы.bat" --check-server
set "RC=%ERRORLEVEL%"
popd
pause
exit /b %RC%
