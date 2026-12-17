@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
set "REMA_AVITO_FIREFOX_PROFILE=avito-firefox-desktop-profile"
"%PY%" ..\outputs\firefox_avito_probe.py > ..\outputs\avito-firefox-probe.log 2>&1
exit /b %ERRORLEVEL%
