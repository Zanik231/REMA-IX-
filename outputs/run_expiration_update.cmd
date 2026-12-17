@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\prepare_renovation_testdb.py > ..\outputs\expiration-test-restore.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\test_avito_work.py > ..\outputs\expiration-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\deactivate_expired_avito.py > ..\outputs\avito-expiration-update.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\final_parser_verification.py > ..\outputs\expiration-final-health.log 2>&1
exit /b %ERRORLEVEL%
