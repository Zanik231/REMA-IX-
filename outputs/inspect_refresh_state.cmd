@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\inspect_refresh_state.py > ..\outputs\refresh-inspect.log 2>&1
exit /b %ERRORLEVEL%
