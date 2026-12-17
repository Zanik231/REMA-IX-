@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\prepare_renovation_testdb.py > ..\outputs\refresh-test-restore.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\validate_redistribution.py > ..\outputs\redistribution-clone-check.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" scripts\redistribute_renovation.py --apply > ..\outputs\redistribution-result.json 2> ..\outputs\redistribution-errors.log
if errorlevel 1 exit /b 1
"%PY%" scripts\refresh_avito_media.py > ..\outputs\avito-refresh.log 2>&1
set "REFRESH_RESULT=%ERRORLEVEL%"
"%PY%" ..\outputs\final_parser_verification.py > ..\outputs\refresh-final-verification.log 2>&1
if errorlevel 1 exit /b 1
exit /b %REFRESH_RESULT%
