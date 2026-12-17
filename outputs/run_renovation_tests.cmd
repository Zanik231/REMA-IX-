@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\prepare_renovation_testdb.py > ..\outputs\renovation-test-restore.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\test_renovation.py > ..\outputs\renovation-tests.log 2>&1
exit /b %ERRORLEVEL%
