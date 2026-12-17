@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\release3_browser_check.py > ..\outputs\release3-browser-check.log 2>&1
exit /b %ERRORLEVEL%
