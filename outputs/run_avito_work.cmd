@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\test_avito_work.py > ..\outputs\avito-tests.log 2>&1
if errorlevel 1 exit /b 1
rem The live probe already returned HTTP 429; do not retry it here.
exit /b %ERRORLEVEL%
