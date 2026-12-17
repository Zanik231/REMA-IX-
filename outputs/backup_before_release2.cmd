@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\backup_before_release2.py > ..\outputs\release2-backup.log 2>&1
exit /b %ERRORLEVEL%
