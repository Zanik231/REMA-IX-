@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\probe_cian_session.py > ..\outputs\cian-session-probe.log 2>&1
exit /b %ERRORLEVEL%
