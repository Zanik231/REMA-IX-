@echo off
setlocal
powershell -NoProfile -File C:\SharedFiles\REMA\outputs\inspect_avito_browser.ps1 > C:\SharedFiles\REMA\outputs\avito-browser-inventory.json 2>&1
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" scripts\refresh_avito_media.py --headed --channel chrome --limit 1 > ..\outputs\avito-headed-retry.log 2>&1
exit /b %ERRORLEVEL%
