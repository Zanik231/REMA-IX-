@echo off
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\pagination_browser_check.py > ..\outputs\pagination-browser-check.log 2>&1
exit /b %ERRORLEVEL%
