@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\test_renovation.py > ..\outputs\renovation-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" scripts\normalize_renovation.py --apply > ..\outputs\renovation-migration.json 2> ..\outputs\renovation-migration-errors.log
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\inspect_renovation.py > ..\outputs\renovation-after.log 2>&1
exit /b %ERRORLEVEL%
