@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\recover_archive_finish.py > ..\outputs\archive-finish-plan.log 2>&1
exit /b %ERRORLEVEL%
