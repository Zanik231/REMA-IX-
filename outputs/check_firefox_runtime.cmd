@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\check_firefox_runtime.py > ..\outputs\firefox-runtime.log 2>&1
exit /b %ERRORLEVEL%
