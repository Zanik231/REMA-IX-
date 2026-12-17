@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\check_avito_imported_session.py > ..\outputs\avito-imported-session-check.log 2>&1
exit /b %ERRORLEVEL%
