@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\history_browser_check.py > ..\outputs\history-browser-check.log 2>&1
exit /b %ERRORLEVEL%
