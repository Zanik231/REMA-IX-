@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\deploy_browser_check.py > ..\outputs\deploy-browser-check.log 2>&1
exit /b %ERRORLEVEL%
