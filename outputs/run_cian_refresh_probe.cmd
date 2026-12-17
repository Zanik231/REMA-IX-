@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -u scripts\refresh_cian_screenshots.py --limit 5 > ..\outputs\cian-refresh-probe.log 2>&1
exit /b %ERRORLEVEL%
