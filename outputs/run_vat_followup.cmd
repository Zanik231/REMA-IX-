@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m unittest discover -s tests -p test_vat*.py > ..\outputs\vat-parser-followup-tests.log 2>&1
if errorlevel 1 exit /b 1
call backfill_nds.bat --apply > ..\outputs\vat-backfill-followup.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\check_vat_database.py > ..\outputs\vat-database-verification.log 2>&1
