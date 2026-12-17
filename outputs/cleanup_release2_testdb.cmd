@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\cleanup_release2_testdb.py > ..\outputs\release2-cleanup.log 2>&1
exit /b %ERRORLEVEL%
