@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\preview_browser_check.py > ..\outputs\preview-browser-check.log 2>&1
exit /b %ERRORLEVEL%
